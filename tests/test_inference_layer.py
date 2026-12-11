"""Tests for embodied_ops.inference contracts, ownership-safe leases, and GraspGen client."""

from __future__ import annotations

import json
import math
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from embodied_ops.inference import (
    ExternalEndpointProvider,
    GraspGenHttpClient,
    GraspGenHttpError,
    InferenceEndpoint,
    InferenceLeaseError,
    JointActionContract,
    ManagedInferenceLease,
    ManagedResource,
)


def test_joint_action_contract_roundtrip_and_gripper_bounds() -> None:
    ref = (0.1, -0.2, 0.3, 0.4, -0.5, 0.6)
    abs_chunk = (
        (0.15, -0.1, 0.3, 0.45, -0.5, 0.7),
        (0.20, 0.0, 0.35, 0.50, -0.4, 0.8),
    )
    rel = JointActionContract.to_relative_chunk(ref, abs_chunk)
    rebuilt = JointActionContract.to_absolute_chunk(ref, rel)
    for step_orig, step_rebuilt in zip(abs_chunk, rebuilt):
        assert step_rebuilt == pytest.approx(step_orig)

    with pytest.raises(ValueError, match="finite"):
        JointActionContract.to_relative_chunk(ref, ((math.nan,) * 6,))

    assert JointActionContract.normalize_gripper(
        52.0, min_value=0.0, max_value=104.0
    ) == pytest.approx(0.5)
    assert JointActionContract.denormalize_gripper(
        0.5, min_value=0.0, max_value=104.0
    ) == pytest.approx(52.0)


def test_managed_inference_lease_borrowed_survival_rollback_and_primary_exc_preservation() -> None:
    worker_alive = [True]
    tunnel_alive = [False]
    log: list[str] = []

    worker = ManagedResource.from_lifecycle(
        "remote-worker",
        is_alive=lambda: worker_alive[0],
        start=lambda: (worker_alive.__setitem__(0, True), log.append("start:worker"))[1],
        stop=lambda: (worker_alive.__setitem__(0, False), log.append("stop:worker"))[1],
    )
    tunnel = ManagedResource.from_lifecycle(
        "ssh-tunnel",
        is_alive=lambda: tunnel_alive[0],
        start=lambda: (tunnel_alive.__setitem__(0, True), log.append("start:tunnel"))[1],
        stop=lambda: (tunnel_alive.__setitem__(0, False), log.append("stop:tunnel"))[1],
    )
    ep = InferenceEndpoint(url="http://127.0.0.1:8816", protocol="http", model_id="graspgenx")
    lease = ManagedInferenceLease(ep, resources=(worker, tunnel))

    with lease as acquired:
        assert acquired == ep
        assert lease.borrowed_resources == ("remote-worker",)
        assert lease.owned_resources == ("ssh-tunnel",)
        # Re-entrant entry must be blocked.
        with pytest.raises(InferenceLeaseError, match="cannot be entered"):
            with lease:
                pass

    assert worker_alive[0] is True
    assert tunnel_alive[0] is False
    assert log == ["start:tunnel", "stop:tunnel"]

    # Partial start inside resource.start() rolls back automatically.
    partial_alive = [False]

    def partial_start() -> None:
        partial_alive[0] = True
        raise RuntimeError("wait_ready_failed")

    partial_res = ManagedResource.from_lifecycle(
        "partial-worker",
        is_alive=lambda: partial_alive[0],
        start=partial_start,
        stop=lambda: partial_alive.__setitem__(0, False),
    )
    with pytest.raises(RuntimeError, match="wait_ready_failed"):
        with ManagedInferenceLease(ep, resources=(partial_res,)):
            pass
    assert partial_alive[0] is False

    # Primary body exception MUST NOT be masked by cleanup error, and failed cleanup is retained!
    cleanup_sink: list[list[tuple[str, Exception]]] = []
    fail_stop = [True]

    def flaky_stop() -> None:
        if fail_stop[0]:
            raise OSError("tmux stuck")

    flaky = ManagedResource.from_lifecycle(
        "flaky-tunnel",
        is_alive=lambda: False,
        start=lambda: None,
        stop=flaky_stop,
    )
    lease2 = ManagedInferenceLease(ep, resources=(flaky,), on_cleanup_error=cleanup_sink.append)
    with pytest.raises(ValueError, match="primary_body_failure"):
        with lease2:
            raise ValueError("primary_body_failure")
    assert lease2.failed_cleanups == ("flaky-tunnel",)
    assert len(cleanup_sink) == 1

    # Re-entering while failed cleanups remain unresolved is blocked until retried.
    with pytest.raises(InferenceLeaseError, match="unresolved failed cleanups"):
        with lease2:
            pass
    fail_stop[0] = False
    assert lease2.retry_failed_cleanups() == []
    assert lease2.failed_cleanups == ()


def test_graspgen_http_client_decodes_valid_and_structured_error_responses() -> None:
    mode = ["ok"]

    class _FakeGraspHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if mode[0] == "html":
                self._send(200, b"<html>bad gateway</html>", "text/html")
                return
            if mode[0] == "empty":
                self._send(200, b"")
                return
            if mode[0] == "list":
                self._send(200, b"[1, 2, 3]")
                return
            self._send(200, json.dumps({"ok": True, "model": "graspgenx-v1"}).encode("utf-8"))

        def do_POST(self):
            _ = self.rfile.read(int(self.headers["Content-Length"]))
            if mode[0] == "422":
                self._send(422, json.dumps({"detail": "point cloud too sparse"}).encode("utf-8"))
                return
            self._send(
                200, json.dumps({"ok": True, "candidates": [{"score": 0.92}]}).encode("utf-8")
            )

    httpd = HTTPServer(("127.0.0.1", 0), _FakeGraspHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        provider = ExternalEndpointProvider(
            {"graspgen": InferenceEndpoint(url=base_url, protocol="http", model_id="graspgenx-v1")}
        )
        with provider.acquire("graspgen") as ep:
            client = GraspGenHttpClient(ep.url)
            assert client.health()["model"] == "graspgenx-v1"
            res = client.infer_from_depth_b64(
                depth_mm_b64="AAAA",
                height=480,
                width=640,
                fx=600.0,
                fy=600.0,
                cx=320.0,
                cy=240.0,
                bbox_xyxy=(10, 20, 100, 120),
            )
            assert res["ok"] is True

            mode[0] = "422"
            with pytest.raises(GraspGenHttpError) as exc_info:
                client.infer_from_pointcloud(object_pc=[(0.1, 0.2, 0.5)])
            assert exc_info.value.status_code == 422
            assert "point cloud too sparse" in exc_info.value.detail

            for bad_mode in ("html", "empty", "list"):
                mode[0] = bad_mode
                with pytest.raises(GraspGenHttpError):
                    client.health()
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2.0)
