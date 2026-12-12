"""Zero-dependency MCP JSON-RPC 2.0 stdio bridge over ``SkillRegistry`` or HTTP."""

from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, TextIO
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .registry import SkillRegistry

MCP_PROTOCOL_VERSION = "2024-11-05"


class SkillMcpBridge:
    """Exposes a robot's registered skills as MCP tools over JSON-RPC 2.0 stdio.

    Key concurrency guarantees:
      - Dedicated stop-control executor (never shared with slow metadata or read calls).
      - Bounded pending worker requests via non-blocking semaphore; excess requests
        fail fast with ``OVERLOADED`` instead of building an unbounded backlog.
      - Pre-stop queued mutations capture ``stop_generation`` at ingress so a queued
        mutation can never execute after a stop was acknowledged.
      - Completed futures are discarded immediately on completion (no memory growth).
      - Every request receives a JSON-RPC response even if an internal error occurs.
    """

    def __init__(
        self,
        *,
        registry: SkillRegistry | None = None,
        skill_url: str | None = None,
        server_name: str = "embodied-robot-skills",
        server_version: str = "1.0.0",
        max_workers: int = 4,
        max_pending_requests: int = 8,
        http_timeout_s: float = 120.0,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> None:
        if (registry is None) == (skill_url is None):
            raise ValueError("specify exactly one of registry or skill_url")
        if max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        if max_pending_requests < max_workers:
            max_pending_requests = max_workers
        self.registry = registry
        if self.registry is not None:
            self.registry.freeze()
        self.skill_url = skill_url.rstrip("/") if skill_url is not None else None
        self.server_name = server_name
        self.server_version = server_version
        self.http_timeout_s = float(http_timeout_s)
        self._stdin = stdin if stdin is not None else sys.stdin
        self._stdout = stdout if stdout is not None else sys.stdout
        self._write_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="mcp-skill")
        self._meta_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="mcp-meta")
        self._stop_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mcp-stop")
        self._pending_sem = threading.BoundedSemaphore(max_pending_requests)
        self._in_flight_lock = threading.Lock()
        self._in_flight: set[Future[None]] = set()
        self._active_calls: dict[Any, str] = {}
        self._cached_access: dict[str, str] = {}
        self._server_stop_gen: int | None = None
        self._local_stop_epoch: int = 0
        self._stop_gen_lock = threading.Lock()

    def _http_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        assert self.skill_url is not None
        data = None if payload is None else json.dumps(payload, allow_nan=False).encode("utf-8")
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = Request(f"{self.skill_url}{path}", data=data, headers=headers, method=method)
        try:
            with urlopen(
                req, timeout=self.http_timeout_s if timeout_s is None else timeout_s
            ) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    return {
                        "ok": False,
                        "reason": "INVALID_UPSTREAM_RESPONSE",
                        "detail": "skill server returned non-object JSON",
                    }
                return parsed
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(body)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
            return {"ok": False, "reason": f"HTTP_{exc.code}", "detail": body[:500] or str(exc)}
        except (TimeoutError, socket.timeout):
            return {
                "ok": False,
                "reason": "UNKNOWN_OUTCOME_TIMEOUT",
                "detail": "skill server request timed out; inspect robot state before retrying",
            }
        except URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                return {
                    "ok": False,
                    "reason": "UNKNOWN_OUTCOME_TIMEOUT",
                    "detail": "skill server request timed out; inspect robot state before retrying",
                }
            return {"ok": False, "reason": "TRANSPORT_ERROR", "detail": str(exc.reason)}
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return {"ok": False, "reason": "INVALID_UPSTREAM_RESPONSE", "detail": str(exc)}
        except OSError as exc:
            return {"ok": False, "reason": "TRANSPORT_ERROR", "detail": str(exc)}

    def list_tools(self) -> list[dict[str, Any]]:
        if self.registry is not None:
            tools = self.registry.mcp_tools()
            for entry in self.registry.catalog()["skills"]:
                self._cached_access[entry["mcp_name"]] = entry["access"]
                self._cached_access[entry["name"]] = entry["access"]
            return tools
        catalog = self._http_json("GET", "/api/skills/catalog", timeout_s=10.0)
        if not catalog.get("ok", False):
            raise RuntimeError(
                f"failed to fetch skill catalog: {catalog.get('reason')} ({catalog.get('detail', '')})"
            )
        gate_info = catalog.get("gate")
        if isinstance(gate_info, dict) and isinstance(gate_info.get("stop_generation"), int):
            with self._stop_gen_lock:
                self._server_stop_gen = max(
                    self._server_stop_gen or 0, int(gate_info["stop_generation"])
                )
        skills = catalog.get("skills")
        if not isinstance(skills, list):
            raise RuntimeError("skill catalog response missing skills list")
        tools: list[dict[str, Any]] = []
        for entry in skills:
            mcp_name = str(entry["mcp_name"])
            self._cached_access[mcp_name] = str(entry.get("access", "read"))
            self._cached_access[str(entry["name"])] = str(entry.get("access", "read"))
            tools.append(
                {
                    "name": mcp_name,
                    "description": str(entry["description"]),
                    "inputSchema": dict(
                        entry.get("input_schema", {"type": "object", "properties": {}})
                    ),
                }
            )
        return tools

    def _is_control_tool(self, tool_name: str) -> bool:
        if self.registry is not None:
            try:
                return self.registry.spec(tool_name).access == "control"
            except KeyError:
                return tool_name in ("stop", "robot_stop")
        if tool_name in self._cached_access:
            return self._cached_access[tool_name] == "control"
        return tool_name in ("stop", "robot_stop")

    def _is_read_tool(self, tool_name: str) -> bool:
        if self.registry is not None:
            try:
                return self.registry.spec(tool_name).access == "read"
            except KeyError:
                return False
        return self._cached_access.get(tool_name) == "read"

    def _is_hashable_id(self, value: Any) -> bool:
        return isinstance(value, (str, int)) and not isinstance(value, bool)

    def _current_stop_gen(self) -> int | None:
        if self.registry is not None:
            return self.registry.gate.stop_generation
        with self._stop_gen_lock:
            return self._server_stop_gen

    def _current_local_epoch(self) -> int:
        with self._stop_gen_lock:
            return self._local_stop_epoch

    def _bump_local_epoch(self) -> int:
        with self._stop_gen_lock:
            self._local_stop_epoch += 1
            return self._local_stop_epoch

    def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        expected_stop_generation: int | None = None,
        expected_local_epoch: int | None = None,
    ) -> dict[str, Any]:
        args = {} if arguments is None else arguments
        if self._is_control_tool(tool_name):
            self._bump_local_epoch()
            if self.registry is not None:
                return self.registry.request_stop(str(args.get("reason", "mcp_stop"))).to_dict()
            res = self._http_json(
                "POST",
                "/api/skills/stop",
                {"reason": str(args.get("reason", "mcp_stop"))},
                timeout_s=10.0,
            )
            if isinstance(res.get("stop_generation"), int):
                with self._stop_gen_lock:
                    self._server_stop_gen = max(
                        self._server_stop_gen or 0, int(res["stop_generation"])
                    )
            return res

        if expected_local_epoch is not None and self._current_local_epoch() != expected_local_epoch:
            return {
                "ok": False,
                "reason": "CANCELLED",
                "detail": "cancelled by stop before dispatch",
            }

        if self.registry is not None:
            return self.registry.invoke(
                tool_name,
                args,
                caller="mcp",
                expected_stop_generation=expected_stop_generation,
            ).to_dict()

        cur_gen = self._current_stop_gen()
        if (
            expected_stop_generation is not None
            and cur_gen is not None
            and cur_gen != expected_stop_generation
        ):
            return {
                "ok": False,
                "reason": "CANCELLED",
                "detail": "cancelled by stop before HTTP dispatch",
            }
        body: dict[str, Any] = {"skill": tool_name, "arguments": args}
        if expected_stop_generation is not None:
            body["expected_stop_generation"] = expected_stop_generation
        return self._http_json("POST", "/api/skills/invoke", body)

    def _write_message(self, payload: dict[str, Any]) -> None:
        try:
            line = json.dumps(payload, allow_nan=False) + "\n"
        except (TypeError, ValueError) as exc:
            fallback = {
                "jsonrpc": "2.0",
                "id": payload.get("id"),
                "error": {"code": -32603, "message": f"Response serialization failed: {exc}"},
            }
            line = json.dumps(fallback, allow_nan=False) + "\n"
        with self._write_lock:
            self._stdout.write(line)
            self._stdout.flush()

    def handle_request(
        self,
        request: dict[str, Any],
        *,
        expected_stop_generation: int | None = None,
        expected_local_epoch: int | None = None,
    ) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 request synchronously and return its response."""
        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}

        if method == "notifications/initialized":
            return None

        if method == "notifications/cancelled":
            cancel_id = params.get("requestId") if isinstance(params, dict) else None
            if not self._is_hashable_id(cancel_id):
                return None
            with self._in_flight_lock:
                tool_name = self._active_calls.get(cancel_id)
            if tool_name is None or self._is_read_tool(tool_name):
                return None
            # Honor MCP cancellation notifications only for an active non-read call.
            if self.registry is not None:
                self.registry.request_stop("mcp_cancelled")
            else:
                res = self._http_json(
                    "POST", "/api/skills/stop", {"reason": "mcp_cancelled"}, timeout_s=5.0
                )
                if isinstance(res.get("stop_generation"), int):
                    with self._stop_gen_lock:
                        self._server_stop_gen = max(
                            self._server_stop_gen or 0, int(res["stop_generation"])
                        )
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": self.server_name, "version": self.server_version},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            try:
                tools = self.list_tools()
            except Exception as exc:  # noqa: BLE001
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32000, "message": str(exc)},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}}

        if method == "tools/call":
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "tools/call requires string params.name"},
                }
            tool_name = params["name"]
            raw_args = params.get("arguments") or {}
            if not isinstance(raw_args, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32602,
                        "message": "tools/call params.arguments must be an object",
                    },
                }
            result = self.call_tool(
                tool_name,
                raw_args,
                expected_stop_generation=expected_stop_generation,
                expected_local_epoch=expected_local_epoch,
            )
            is_error = not bool(result.get("ok", True))
            image = result.get("image_jpeg_b64")
            content = []
            if isinstance(image, str) and image:
                content.append({"type": "image", "data": image, "mimeType": "image/jpeg"})
                result = {k: v for k, v in result.items() if k != "image_jpeg_b64"}
            try:
                text = json.dumps(result, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError) as exc:
                is_error = True
                text = json.dumps(
                    {"ok": False, "reason": "SERIALIZATION_ERROR", "detail": str(exc)},
                    allow_nan=False,
                )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [*content, {"type": "text", "text": text}],
                    "isError": is_error,
                },
            }

        if req_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method!r}"},
        }

    def serve_stdio(self) -> None:
        """Read newline-delimited JSON-RPC messages from stdin until EOF."""
        try:
            for raw_line in self._stdin:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    req = json.loads(line)
                except json.JSONDecodeError as exc:
                    self._write_message(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {"code": -32700, "message": f"Parse error: {exc}"},
                        }
                    )
                    continue
                if not isinstance(req, dict):
                    self._write_message(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {"code": -32600, "message": "Request must be a JSON object"},
                        }
                    )
                    continue

                method = req.get("method")
                req_id = req.get("id")
                if req_id is not None and not self._is_hashable_id(req_id):
                    self._write_message(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {
                                "code": -32600,
                                "message": "Request id must be string or integer",
                            },
                        }
                    )
                    continue
                params = req.get("params") if isinstance(req.get("params"), dict) else {}
                tool_name = str(params.get("name", "")) if method == "tools/call" else ""
                is_cancel = method == "notifications/cancelled"
                if is_cancel:
                    cancel_id = params.get("requestId")
                    if not self._is_hashable_id(cancel_id):
                        continue
                    with self._in_flight_lock:
                        cancelled_tool = self._active_calls.get(cancel_id)
                    if cancelled_tool is None or self._is_read_tool(cancelled_tool):
                        continue
                is_control_call = method == "tools/call" and self._is_control_tool(tool_name)
                is_stop = is_control_call or is_cancel
                is_meta = method in (
                    "initialize",
                    "ping",
                    "tools/list",
                    "notifications/initialized",
                )
                track_call_id = (
                    req_id
                    if method == "tools/call" and not is_stop and req_id is not None
                    else None
                )

                if is_stop:
                    if is_control_call:
                        self._bump_local_epoch()
                    executor = self._stop_pool
                    use_sem = False
                elif is_meta:
                    executor = self._meta_pool
                    use_sem = False
                else:
                    if not self._pending_sem.acquire(blocking=False):
                        if req.get("id") is not None:
                            self._write_message(
                                {
                                    "jsonrpc": "2.0",
                                    "id": req.get("id"),
                                    "result": {
                                        "content": [
                                            {
                                                "type": "text",
                                                "text": json.dumps(
                                                    {
                                                        "ok": False,
                                                        "reason": "OVERLOADED",
                                                        "detail": "too many concurrent MCP requests",
                                                    }
                                                ),
                                            }
                                        ],
                                        "isError": True,
                                    },
                                }
                            )
                        continue
                    executor = self._pool
                    use_sem = True

                if track_call_id is not None:
                    with self._in_flight_lock:
                        self._active_calls[track_call_id] = tool_name

                ingress_stop_gen = self._current_stop_gen()
                ingress_local_epoch = self._current_local_epoch()

                def _dispatch(
                    message: dict[str, Any] = req,
                    release_sem: bool = use_sem,
                    stop_gen: int | None = ingress_stop_gen,
                    local_epoch: int = ingress_local_epoch,
                    tracked_id: Any = track_call_id,
                ) -> None:
                    try:
                        resp = self.handle_request(
                            message,
                            expected_stop_generation=stop_gen,
                            expected_local_epoch=local_epoch,
                        )
                        if resp is not None:
                            self._write_message(resp)
                    except Exception as exc:  # noqa: BLE001
                        if message.get("id") is not None:
                            self._write_message(
                                {
                                    "jsonrpc": "2.0",
                                    "id": message.get("id"),
                                    "error": {"code": -32603, "message": str(exc)},
                                }
                            )
                    finally:
                        if tracked_id is not None:
                            with self._in_flight_lock:
                                self._active_calls.pop(tracked_id, None)
                        if release_sem:
                            self._pending_sem.release()

                fut = executor.submit(_dispatch)
                with self._in_flight_lock:
                    self._in_flight.add(fut)
                fut.add_done_callback(self._discard_future)
        finally:
            self.close()

    def _discard_future(self, fut: Future[None]) -> None:
        with self._in_flight_lock:
            self._in_flight.discard(fut)

    def close(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=False)
        self._meta_pool.shutdown(wait=True, cancel_futures=False)
        self._stop_pool.shutdown(wait=True, cancel_futures=False)


def run_skill_mcp_stdio(
    *,
    default_url: str,
    server_name: str,
    server_version: str = "1.0.0",
    description: str | None = None,
    argv: list[str] | None = None,
) -> int:
    """Standard CLI entrypoint bridging a robot Skill HTTP server over MCP stdio."""
    parser = argparse.ArgumentParser(description=description or f"{server_name} MCP stdio bridge")
    parser.add_argument(
        "--skill-url",
        default=default_url,
        help=f"Skill HTTP server URL (default: {default_url})",
    )
    args = parser.parse_args(argv)
    bridge = SkillMcpBridge(
        skill_url=args.skill_url,
        server_name=server_name,
        server_version=server_version,
    )
    bridge.serve_stdio()
    return 0
