"""Zero-dependency stdlib HTTP JSON server over ``SkillRegistry``."""

from __future__ import annotations

import json
import math
import signal
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from ..runtime.camera import CameraReader, _is_valid_role_segment
from .registry import SkillRegistry

DEFAULT_MAX_BODY_BYTES = 2 * 1024 * 1024
DEFAULT_SOCKET_TIMEOUT_S = 15.0


@dataclass(frozen=True, slots=True)
class RouteBinding:
    """Maps a robot-owned HTTP route onto a registered skill."""

    method: str  # "GET" | "POST" | "DELETE"
    path: str
    skill_name: str
    arg_builder: Callable[[dict[str, Any], dict[str, list[str]]], dict[str, Any]] | None = None


CustomHandler = Callable[
    [str, dict[str, list[str]], bytes | None],
    tuple[int, str, bytes] | None,
]


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class SkillHttpServer:
    """Serves canonical ``/api/skills/*`` plus optional robot-owned route bindings."""

    def __init__(
        self,
        registry: SkillRegistry,
        *,
        host: str = "127.0.0.1",
        port: int = 8780,
        routes: Sequence[RouteBinding] = (),
        custom_get_handler: CustomHandler | None = None,
        custom_delete_handler: CustomHandler | None = None,
        health_provider: Callable[[], dict[str, Any]] | None = None,
        camera_reader: CameraReader | Callable[[], CameraReader | None] | None = None,
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        socket_timeout_s: float = DEFAULT_SOCKET_TIMEOUT_S,
        owns_registry_lifecycle: bool = True,
    ) -> None:
        self.registry = registry
        self.host = host
        self.port = int(port)
        self.max_body_bytes = int(max_body_bytes)
        self.socket_timeout_s = float(socket_timeout_s)
        self._owns_registry_lifecycle = bool(owns_registry_lifecycle)
        self._routes: dict[tuple[str, str], RouteBinding] = {
            (binding.method.upper(), binding.path): binding for binding in routes
        }
        self._custom_get_handler = custom_get_handler
        self._custom_delete_handler = custom_delete_handler
        self._health_provider = health_provider
        self._camera_reader = camera_reader
        self._lifecycle_lock = threading.Lock()
        self._httpd: ThreadingHTTPServer | None = None
        self._accept_thread: threading.Thread | None = None
        self._serve_thread_ident: int | None = None
        self._serving_loop: bool = False
        self._closing: bool = False
        self._stop_requested = threading.Event()
        self._workers_lock = threading.Lock()
        self._active_workers: int = 0
        self._workers_cv = threading.Condition(self._workers_lock)

    @property
    def server_address(self) -> tuple[str, int]:
        with self._lifecycle_lock:
            if self._httpd is None:
                return (self.host, self.port)
            addr = self._httpd.server_address
            return (str(addr[0]), int(addr[1]))

    @property
    def url(self) -> str:
        host, port = self.server_address
        return f"http://{host}:{port}"

    def _build_handler_cls(self) -> type[BaseHTTPRequestHandler]:
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = outer.socket_timeout_s

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def handle(self) -> None:
                with outer._workers_lock:
                    outer._active_workers += 1
                try:
                    super().handle()
                finally:
                    with outer._workers_lock:
                        outer._active_workers -= 1
                        if outer._active_workers == 0:
                            outer._workers_cv.notify_all()

            def _send_raw(
                self,
                status: int,
                content_type: str,
                body: bytes,
                *,
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                if extra_headers:
                    for key, value in extra_headers.items():
                        self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                try:
                    body = json.dumps(payload, allow_nan=False).encode("utf-8")
                except (TypeError, ValueError) as exc:
                    fallback = {"ok": False, "reason": "SERIALIZATION_ERROR", "detail": str(exc)}
                    body = json.dumps(fallback, allow_nan=False).encode("utf-8")
                    status = int(HTTPStatus.INTERNAL_SERVER_ERROR)
                self._send_raw(status, "application/json; charset=utf-8", body)

            def _read_json_body(self) -> dict[str, Any] | None:
                raw_len = self.headers.get("Content-Length")
                if raw_len is None:
                    return {}
                try:
                    length = int(raw_len)
                except ValueError:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "reason": "INVALID_CONTENT_LENGTH"},
                    )
                    return None
                if length < 0 or length > outer.max_body_bytes:
                    self._send_json(
                        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                        {"ok": False, "reason": "BODY_TOO_LARGE"},
                    )
                    return None
                if length == 0:
                    return {}
                chunks: list[bytes] = []
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(remaining)
                    if not chunk:
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {"ok": False, "reason": "INCOMPLETE_BODY"},
                        )
                        return None
                    chunks.append(chunk)
                    remaining -= len(chunk)
                raw = b"".join(chunks)
                try:
                    parsed = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "reason": "INVALID_JSON", "detail": str(exc)},
                    )
                    return None
                if not isinstance(parsed, dict):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {
                            "ok": False,
                            "reason": "INVALID_JSON",
                            "detail": "body must be a JSON object",
                        },
                    )
                    return None
                return parsed

            def _dispatch_binding(
                self,
                binding: RouteBinding,
                body: dict[str, Any],
                query: dict[str, list[str]],
            ) -> None:
                try:
                    args = (
                        binding.arg_builder(body, query)
                        if binding.arg_builder is not None
                        else body
                    )
                except (ValueError, TypeError, KeyError) as exc:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "reason": "INVALID_ARGUMENTS", "detail": str(exc)},
                    )
                    return
                result = outer.registry.invoke(binding.skill_name, args, caller="http")
                self._send_json(result.status_code, result.to_dict())

            def do_GET(self) -> None:
                parsed = urlsplit(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)

                if path in ("/health", "/healthz"):
                    payload = (
                        outer._health_provider()
                        if outer._health_provider is not None
                        else {
                            "ok": True,
                            "robot_id": outer.registry.robot_id,
                            "gate": outer.registry.gate.snapshot(),
                        }
                    )
                    self._send_json(HTTPStatus.OK, payload)
                    return

                if path == "/api/skills/catalog":
                    self._send_json(HTTPStatus.OK, {"ok": True, **outer.registry.catalog()})
                    return

                binding = outer._routes.get(("GET", path))
                if binding is not None:
                    self._dispatch_binding(binding, {}, query)
                    return

                if outer._custom_get_handler is not None:
                    custom = outer._custom_get_handler(path, query, None)
                    if custom is not None:
                        status, content_type, data = custom
                        self._send_raw(status, content_type, data)
                        return

                if (
                    outer._camera_reader is not None
                    and path.startswith("/api/camera/")
                    and path.endswith(".jpg")
                    and path.count("/") == 3
                ):
                    role = unquote(path[len("/api/camera/") : -len(".jpg")])
                    if not _is_valid_role_segment(role):
                        self._send_json(
                            HTTPStatus.NOT_FOUND,
                            {"ok": False, "reason": "NOT_FOUND", "path": path},
                        )
                        return
                    reader = (
                        outer._camera_reader()
                        if callable(outer._camera_reader)
                        else outer._camera_reader
                    )
                    frame = reader.latest_jpeg(role) if reader is not None else None
                    if frame is None:
                        self._send_json(
                            HTTPStatus.NOT_FOUND,
                            {"ok": False, "reason": "NO_FRAME", "detail": f"No frame for {role}"},
                        )
                        return
                    age_s = time.monotonic() - float(frame.monotonic_s)
                    if not math.isfinite(age_s) or age_s < 0.0:
                        self._send_json(
                            HTTPStatus.SERVICE_UNAVAILABLE,
                            {
                                "ok": False,
                                "reason": "INVALID_TIMESTAMP",
                                "detail": f"Invalid future timestamp for {role}",
                            },
                        )
                        return
                    headers = {
                        "X-Frame-Seq": str(frame.seq),
                        "X-Frame-Age-Ms": f"{age_s * 1000.0:.2f}",
                    }
                    self._send_raw(
                        int(HTTPStatus.OK),
                        "image/jpeg",
                        frame.jpeg_bytes,
                        extra_headers=headers,
                    )
                    return

                self._send_json(
                    HTTPStatus.NOT_FOUND, {"ok": False, "reason": "NOT_FOUND", "path": path}
                )

            def do_POST(self) -> None:
                parsed = urlsplit(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)
                body = self._read_json_body()
                if body is None:
                    return

                if path == "/api/skills/invoke":
                    skill_name = body.get("skill")
                    arguments = body.get("arguments", {})
                    exp_gen = body.get("expected_stop_generation")
                    if exp_gen is not None and (
                        isinstance(exp_gen, bool) or not isinstance(exp_gen, int)
                    ):
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {
                                "ok": False,
                                "reason": "INVALID_ARGUMENTS",
                                "detail": "expected_stop_generation must be an integer",
                            },
                        )
                        return
                    if not isinstance(skill_name, str) or not skill_name:
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {
                                "ok": False,
                                "reason": "INVALID_ARGUMENTS",
                                "detail": "missing string field 'skill'",
                            },
                        )
                        return
                    result = outer.registry.invoke(
                        skill_name,
                        arguments,
                        caller="http",
                        expected_stop_generation=exp_gen,
                    )
                    self._send_json(result.status_code, result.to_dict())
                    return

                if path == "/api/skills/stop":
                    reason = str(body.get("reason", "http_stop"))
                    result = outer.registry.request_stop(reason)
                    self._send_json(result.status_code, result.to_dict())
                    return

                binding = outer._routes.get(("POST", path))
                if binding is not None:
                    self._dispatch_binding(binding, body, query)
                    return

                self._send_json(
                    HTTPStatus.NOT_FOUND, {"ok": False, "reason": "NOT_FOUND", "path": path}
                )

            def do_DELETE(self) -> None:
                parsed = urlsplit(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)

                binding = outer._routes.get(("DELETE", path))
                if binding is not None:
                    self._dispatch_binding(binding, {}, query)
                    return

                if outer._custom_delete_handler is not None:
                    custom = outer._custom_delete_handler(path, query, None)
                    if custom is not None:
                        status, content_type, data = custom
                        self._send_raw(status, content_type, data)
                        return

                self._send_json(
                    HTTPStatus.NOT_FOUND, {"ok": False, "reason": "NOT_FOUND", "path": path}
                )

        return _Handler

    def _require_startable_locked(self) -> None:
        from .execution import ExecutionState

        if self._closing:
            raise RuntimeError("SkillHttpServer is closing")
        if self._httpd is not None:
            raise RuntimeError("SkillHttpServer is already running")
        if self._owns_registry_lifecycle and self.registry.gate.state in (
            ExecutionState.CLOSING,
            ExecutionState.CLOSED,
        ):
            raise RuntimeError("cannot start SkillHttpServer on a closed registry gate")

    def start(self) -> str:
        """Start the HTTP server in a background daemon thread and return its URL."""
        with self._lifecycle_lock:
            self._require_startable_locked()
            self._stop_requested.clear()
            self.registry.freeze()
            httpd = _ReusableThreadingHTTPServer((self.host, self.port), self._build_handler_cls())
            self._httpd = httpd

            def _run() -> None:
                with self._lifecycle_lock:
                    self._serve_thread_ident = threading.get_ident()
                    self._serving_loop = True
                try:
                    httpd.serve_forever(poll_interval=0.1)
                finally:
                    with self._lifecycle_lock:
                        self._serving_loop = False
                        self._serve_thread_ident = None

            self._accept_thread = threading.Thread(
                target=_run,
                name=f"skill-http-{self.registry.robot_id}",
                daemon=True,
            )
            self._accept_thread.start()
            addr = httpd.server_address
            return f"http://{addr[0]}:{addr[1]}"

    def serve_forever(self, *, on_ready: Callable[[str], None] | None = None) -> None:
        with self._lifecycle_lock:
            self._require_startable_locked()
            if self._stop_requested.is_set():
                return
            self.registry.freeze()
            httpd = _ReusableThreadingHTTPServer((self.host, self.port), self._build_handler_cls())
            if self._stop_requested.is_set():
                httpd.server_close()
                return
            self._httpd = httpd
            self._serve_thread_ident = threading.get_ident()
            self._serving_loop = True
            addr = httpd.server_address
        try:
            if on_ready is not None:
                on_ready(f"http://{addr[0]}:{addr[1]}")
            httpd.serve_forever(poll_interval=0.1)
        finally:
            with self._lifecycle_lock:
                self._serving_loop = False
                self._serve_thread_ident = None

    def request_stop(self) -> None:
        """Signal the accept loop to exit without deadlocking if called from the serve thread."""
        self._stop_requested.set()
        if self._owns_registry_lifecycle:
            self.registry.gate.begin_close("http_shutdown")
        with self._lifecycle_lock:
            httpd = self._httpd
            serving = self._serving_loop
            same_thread = self._serve_thread_ident == threading.get_ident()
        if httpd is None or not serving:
            return
        if same_thread:
            threading.Thread(target=httpd.shutdown, name="skill-http-stop", daemon=True).start()
        else:
            httpd.shutdown()

    def close(self, *, timeout_s: float = 5.0) -> bool:
        """Stop accepting requests, signal active skills, and drain workers within ``timeout_s``."""
        deadline = time.monotonic() + max(0.1, float(timeout_s))
        self._stop_requested.set()
        with self._lifecycle_lock:
            self._closing = True
            httpd = self._httpd
            accept_thread = self._accept_thread
            serving = self._serving_loop
            same_thread = self._serve_thread_ident == threading.get_ident()

        if self._owns_registry_lifecycle:
            self.registry.gate.begin_close("http_shutdown")

        try:
            if httpd is not None and serving:
                if same_thread:
                    threading.Thread(
                        target=httpd.shutdown, name="skill-http-stop", daemon=True
                    ).start()
                else:
                    httpd.shutdown()
            if accept_thread is not None and accept_thread is not threading.current_thread():
                accept_thread.join(timeout=max(0.05, deadline - time.monotonic()))
            if httpd is not None:
                httpd.server_close()

            gate_idle = self.registry.gate.wait_until_idle(
                timeout_s=max(0.05, deadline - time.monotonic())
            )
            with self._workers_lock:
                workers_idle = self._workers_cv.wait_for(
                    lambda: self._active_workers == 0,
                    timeout=max(0.05, deadline - time.monotonic()),
                )
            return gate_idle and workers_idle
        finally:
            with self._lifecycle_lock:
                if self._httpd is httpd:
                    self._httpd = None
                    self._accept_thread = None
                self._closing = False


def run_skill_http_server(
    server_factory: Callable[[], SkillHttpServer],
    *,
    on_stop: Callable[[str], Any] | None = None,
    on_close: Callable[[], None] | None = None,
    ready_message: str | None = None,
    close_timeout_s: float = 5.0,
) -> int:
    """Run a ``SkillHttpServer`` in the foreground with SIGTERM/SIGINT graceful drain."""
    server: SkillHttpServer | None = None
    prev_term = signal.getsignal(signal.SIGTERM)
    installed_sigterm = False
    stop_triggered = threading.Event()
    try:
        server = server_factory()

        def _dispatch_sigterm() -> None:
            if on_stop is not None:
                on_stop("sigterm")
            if server is not None:
                server.request_stop()

        def _on_term(_signum: int, _frame: Any) -> None:
            # Never acquire server locks synchronously on the signal-interrupted main thread.
            if stop_triggered.is_set():
                return
            stop_triggered.set()
            if server is not None:
                server._stop_requested.set()
            threading.Thread(
                target=_dispatch_sigterm,
                name="skill-http-sigterm",
                daemon=True,
            ).start()

        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, _on_term)
            installed_sigterm = True

        def _announce(_url: str) -> None:
            if ready_message:
                print(ready_message, flush=True)

        server.serve_forever(on_ready=_announce)
    except KeyboardInterrupt:
        pass
    finally:
        if installed_sigterm:
            signal.signal(signal.SIGTERM, prev_term)
        try:
            if server is not None:
                server.close(timeout_s=close_timeout_s)
        finally:
            if on_close is not None:
                on_close()
    return 0
