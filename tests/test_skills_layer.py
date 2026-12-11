"""Tests for embodied_ops.skills execution gate, registry, HTTP server, and MCP bridge."""

from __future__ import annotations

import io
import json
import math
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from embodied_ops.skills import (
    ExecutionState,
    RouteBinding,
    SkillBusyError,
    SkillCancelledError,
    SkillClosedError,
    SkillExecutionGate,
    SkillHttpServer,
    SkillMcpBridge,
    SkillRegistry,
    SkillSpec,
)


def _http_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_execution_gate_stop_generation_and_lifecycle() -> None:
    gate = SkillExecutionGate()
    assert gate.state is ExecutionState.IDLE
    gen0 = gate.stop_generation

    with gate.admit("move", expected_stop_generation=gen0) as lease:
        assert gate.state is ExecutionState.ACTIVE
        with pytest.raises(SkillBusyError):
            gate.admit("other")

        cancel = gate.cancel_active("operator_stop")
        assert cancel.signalled is True
        assert cancel.stop_generation == gen0 + 1
        assert lease.token.is_cancelled

    # Pre-stop queued admission with stale generation must be rejected!
    with pytest.raises(SkillCancelledError):
        gate.admit("queued_before_stop", expected_stop_generation=gen0)

    lease2 = gate.admit("grasp")
    gate.begin_close()
    assert gate.state is ExecutionState.CLOSING
    with pytest.raises(SkillClosedError):
        gate.admit("after_close")
    lease2.release()
    assert gate.state is ExecutionState.CLOSED


def test_registry_namespace_collision_freeze_and_nonfinite_result_guard() -> None:
    reg = SkillRegistry(robot_id="test_bot")
    reg.register(
        SkillSpec(name="state", description="Read state", access="read", mcp_name="robot_state"),
        lambda _a, _c: {"ok": True, "clearance": math.inf},  # non-finite result!
    )
    # Canonical name colliding with an existing MCP alias must be rejected.
    with pytest.raises(ValueError, match="collides"):
        reg.register(
            SkillSpec(name="robot_state", description="Shadow", access="mutate"),
            lambda _a, _c: {"ok": True},
        )
    reg.freeze()
    with pytest.raises(RuntimeError, match="frozen"):
        reg.register(
            SkillSpec(name="later", description="Late", access="read"),
            lambda _a, _c: {"ok": True},
        )

    res = reg.invoke("state", {})
    assert res.ok is False
    assert res.status_code == 500
    assert res.payload["reason"] == "SERIALIZATION_ERROR"
    assert "invocation_id" in res.payload


def test_mcp_stop_invalidates_queued_mutation_and_http_clean_shutdown() -> None:
    reg = SkillRegistry(robot_id="galaxea_a1")
    first_started = threading.Event()
    second_ran = [False]

    def move_handler(args: dict, ctx) -> dict:
        if args.get("tag") == "second":
            second_ran[0] = True
            return {"ok": True, "tag": "second"}
        first_started.set()
        for _ in range(200):
            ctx.token.raise_if_cancelled()
            time.sleep(0.01)
        return {"ok": True, "tag": "first"}

    reg.register(
        SkillSpec(name="get_state", description="Read state", access="read"),
        lambda _a, _c: {"ok": True, "robot": "galaxea_a1", "busy": reg.gate.is_busy},
    )
    reg.register(
        SkillSpec(name="move_eef", description="Move EEF", access="mutate"),
        move_handler,
    )
    reg.register(
        SkillSpec(name="stop", description="Stop active motion", access="control"),
        lambda _a, _c: reg.request_stop("mcp_stop"),
    )

    server = SkillHttpServer(
        reg,
        host="127.0.0.1",
        port=0,
        routes=[RouteBinding("GET", "/api/state", "get_state")],
    )
    url = server.start()
    try:
        status, legacy = _http_json(f"{url}/api/state")
        assert status == 200 and legacy["robot"] == "galaxea_a1"

        # With max_workers=1:
        #   req 2: move(first) -> runs immediately
        #   req 3: move(second) -> queued in worker pool BEFORE stop
        #   req 4: robot_stop -> runs on dedicated stop pool, cancels first AND invalidates second!
        lines = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "robot_move_eef", "arguments": {"tag": "first"}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "robot_move_eef", "arguments": {"tag": "second"}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "robot_stop", "arguments": {}},
                }
            ),
        ]
        stream = _DelayedLineStream(lines, delay_before_index=2, wait_event=first_started)
        out_buf = io.StringIO()
        bridge = SkillMcpBridge(
            skill_url=url, max_workers=1, max_pending_requests=4, stdin=stream, stdout=out_buf
        )
        bridge.serve_stdio()

        responses = {
            msg["id"]: msg
            for msg in (json.loads(line) for line in out_buf.getvalue().splitlines() if line)
        }
        assert set(responses) == {1, 2, 3, 4}
        assert second_ran[0] is False  # Critical: queued pre-stop mutation MUST NOT run!
        r2 = json.loads(responses[2]["result"]["content"][0]["text"])
        r3 = json.loads(responses[3]["result"]["content"][0]["text"])
        r4 = json.loads(responses[4]["result"]["content"][0]["text"])
        assert r4["ok"] is True and r4["signalled"] is True
        assert r2["ok"] is False and r2["reason"] == "CANCELLED"
        assert r3["ok"] is False and r3["reason"] in ("CANCELLED", "BUSY")
    finally:
        assert server.close(timeout_s=3.0) is True


class _DelayedLineStream:
    def __init__(
        self, lines: list[str], *, delay_before_index: int, wait_event: threading.Event
    ) -> None:
        self._lines = lines
        self._delay_idx = delay_before_index
        self._wait_event = wait_event

    def __iter__(self):
        for idx, line in enumerate(self._lines):
            if idx == self._delay_idx:
                assert self._wait_event.wait(timeout=3.0)
            yield line + "\n"


def test_gate_run_exclusive_and_http_camera_snapshot():
    import urllib.error
    import urllib.request

    from embodied_ops.runtime import CameraFrame

    gate = SkillExecutionGate()
    assert gate.run_exclusive("move", lambda tok: {"ok": True, "inv": tok.invocation_id})["ok"]

    # Pre-cancelled token short-circuits cleanly
    from embodied_ops.skills import CancellationToken

    cancelled_tok = CancellationToken("pre")
    cancelled_tok.cancel("already_stopped")
    res = gate.run_exclusive("move", lambda _t: {"ok": True}, token=cancelled_tok)
    assert res["ok"] is False and res["reason"] == "CANCELLED"

    # Built-in /api/camera/{role}.jpg served from camera_reader
    class _SingleCam:
        def camera_roles(self) -> tuple[str, ...]:
            return ("front",)

        def latest_jpeg(self, role: str) -> CameraFrame | None:
            if role == "front":
                return CameraFrame(
                    role="front", jpeg_bytes=b"\xff\xd8snap\xff\xd9", seq=12, monotonic_s=1.0
                )
            return None

    reg = SkillRegistry(robot_id="cam-test", gate=gate)
    srv = SkillHttpServer(reg, host="127.0.0.1", port=0, camera_reader=_SingleCam())
    url = srv.start()
    try:
        with urllib.request.urlopen(f"{url}/api/camera/front.jpg", timeout=2.0) as resp:
            assert resp.status == 200
            assert resp.read() == b"\xff\xd8snap\xff\xd9"
            assert resp.headers.get("X-Frame-Seq") == "12"
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"{url}/api/camera/missing.jpg", timeout=2.0)
        assert exc_info.value.code == 404
    finally:
        srv.close()


def test_gate_run_exclusive_rejects_foreign_or_expired_token():
    from embodied_ops.skills import CancellationToken

    gate = SkillExecutionGate()
    foreign = CancellationToken("foreign-id")
    res = gate.run_exclusive("move", lambda _t: {"ok": True}, token=foreign)
    assert res["ok"] is False and res["reason"] == "BUSY"

    # Reusing the genuinely active lease token succeeds
    with gate.admit("outer") as lease:
        ok_res = gate.run_exclusive(
            "inner", lambda tok: {"ok": True, "id": tok.invocation_id}, token=lease.token
        )
        assert ok_res == {"ok": True, "id": lease.invocation_id}
    # After lease exit, the same token is expired and rejected
    expired_res = gate.run_exclusive("after", lambda _t: {"ok": True}, token=lease.token)
    assert expired_res["ok"] is False and expired_res["reason"] == "BUSY"


def test_gate_run_exclusive_pins_lease_even_if_outer_lease_releases():
    gate = SkillExecutionGate()
    entered = threading.Event()
    proceed = threading.Event()
    observed_cancel = []

    lease = gate.admit("outer")

    def _worker() -> None:
        def _body(tok):
            entered.set()
            proceed.wait(timeout=2.0)
            observed_cancel.append(tok.is_cancelled)
            return {"ok": True}

        gate.run_exclusive("inner", _body, token=lease.token)

    t = threading.Thread(target=_worker)
    t.start()
    assert entered.wait(timeout=2.0)

    # Release outer lease while inner callback is still executing
    lease.release()
    assert gate.is_busy is True
    # A second mutation must still be rejected as BUSY
    second = gate.run_exclusive("other", lambda _t: {"ok": True})
    assert second["ok"] is False and second["reason"] == "BUSY"
    # Stop must still reach the running inner callback
    outcome = gate.cancel_active("emergency")
    assert outcome.was_active is True
    proceed.set()
    t.join(timeout=2.0)
    assert observed_cancel == [True]
    assert gate.is_busy is False


def test_run_skill_http_server_calls_on_close_even_when_factory_raises():
    from embodied_ops.skills import run_skill_http_server

    closed = []
    with pytest.raises(RuntimeError, match="boom"):
        run_skill_http_server(
            lambda: (_ for _ in ()).throw(RuntimeError("boom")),
            on_close=lambda: closed.append(True),
        )
    assert closed == [True]


def test_run_skill_http_server_handles_sigterm_during_bind():
    import os
    import signal

    from embodied_ops.skills import http as skills_http
    from embodied_ops.skills import run_skill_http_server

    gate = SkillExecutionGate()
    reg = SkillRegistry(robot_id="sigterm-test", gate=gate)
    closed = []
    orig_cls = skills_http._ReusableThreadingHTTPServer

    class _SigtermDuringBind(orig_cls):
        def __init__(self, *args, **kwargs):
            os.kill(os.getpid(), signal.SIGTERM)
            super().__init__(*args, **kwargs)

    skills_http._ReusableThreadingHTTPServer = _SigtermDuringBind
    try:
        rc = run_skill_http_server(
            lambda: SkillHttpServer(reg, host="127.0.0.1", port=0),
            on_close=lambda: closed.append(True),
        )
    finally:
        skills_http._ReusableThreadingHTTPServer = orig_cls

    assert rc == 0
    assert closed == [True]
