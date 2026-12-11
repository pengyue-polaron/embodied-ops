"""Tests for embodied_ops.runtime contracts, camera frames, and atomic session leases."""

from __future__ import annotations

import math

import pytest

from embodied_ops.runtime import (
    ArmSample,
    ArmSpec,
    CameraFrame,
    CommandLeaseUnavailableError,
    CommandSequenceError,
    FailClosedLeaseError,
    RobotSnapshot,
    SessionExpiredError,
    SessionLeaseManager,
    SessionMode,
)


def test_single_arm_and_bimanual_specs_and_snapshot_spec_validation() -> None:
    lo = [-2.8, -0.1, -3.3, -2.8, -1.6, -2.8]
    hi = [2.8, 3.2, 0.0, 2.8, 1.6, 2.8]
    a1_spec = ArmSpec(
        arm_id="arm",
        joint_names=(
            "arm_joint1",
            "arm_joint2",
            "arm_joint3",
            "arm_joint4",
            "arm_joint5",
            "arm_joint6",
        ),
        lower_limits_rad=lo,  # type: ignore[arg-type]
        upper_limits_rad=hi,  # type: ignore[arg-type]
    )
    lo[0] = 999.0  # Original list mutation must not mutate frozen ArmSpec!
    assert a1_spec.lower_limits_rad is not None and a1_spec.lower_limits_rad[0] == -2.8
    assert a1_spec.dof == 6

    left_spec = ArmSpec(arm_id="left", joint_names=("J1", "J2", "J3", "J4", "J5", "J6", "J7"))
    right_spec = ArmSpec(
        arm_id="right",
        joint_names=("J1", "J2", "J3", "J4", "J5", "J6", "J7"),
        has_gripper=False,
    )
    snap = RobotSnapshot(
        robot_id="openarm",
        mode="real",
        arms={
            "left": ArmSample(
                arm_id="left",
                q_rad=(0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6),
                gripper_open_fraction=0.5,
                seq=10,
                monotonic_s=100.00,
            ),
            "right": ArmSample(
                arm_id="right",
                q_rad=(0.0, -0.1, 0.2, 0.3, -0.4, 0.5, 0.6),
                gripper_open_fraction=None,
                seq=11,
                monotonic_s=100.01,
                ft_wrench_n=(0.1, -0.2, 3.5),
            ),
        },
    )
    snap.validate_against_specs((left_spec, right_spec), require_live=True)
    snap.validate_freshness(max_age_s=0.1, now_s=100.05, max_pair_skew_s=0.02)

    # Mismatched gripper presence, wrong DOF, and live=False must all fail.
    bad_gripper = RobotSnapshot(
        robot_id="openarm",
        mode="real",
        arms={
            "left": snap.arm("left"),
            "right": ArmSample(
                arm_id="right",
                q_rad=(0.0,) * 7,
                gripper_open_fraction=0.3,
                seq=12,
                monotonic_s=100.01,
            ),
        },
    )
    with pytest.raises(ValueError, match="has_gripper=False"):
        bad_gripper.validate_against_specs((left_spec, right_spec))

    not_live = RobotSnapshot(robot_id="openarm", mode="real", arms=snap.arms, live=False)
    with pytest.raises(RuntimeError, match="not live"):
        not_live.validate_freshness(max_age_s=1.0, now_s=100.02)


def test_snapshot_rejects_stale_and_skewed_bimanual_pairs() -> None:
    snap = RobotSnapshot(
        robot_id="openarm",
        mode="real",
        arms={
            "left": ArmSample(
                arm_id="left",
                q_rad=(0.0,) * 7,
                gripper_open_fraction=0.0,
                seq=1,
                monotonic_s=100.00,
            ),
            "right": ArmSample(
                arm_id="right",
                q_rad=(0.0,) * 7,
                gripper_open_fraction=1.0,
                seq=2,
                monotonic_s=100.08,
            ),
        },
    )
    with pytest.raises(RuntimeError, match="skew"):
        snap.validate_freshness(max_age_s=0.2, now_s=100.12, max_pair_skew_s=0.05)
    with pytest.raises(RuntimeError, match="stale"):
        snap.validate_freshness(max_age_s=0.05, now_s=100.12)


def test_arm_sample_and_camera_frame_validation() -> None:
    with pytest.raises(ValueError, match="finite"):
        ArmSample(
            arm_id="arm", q_rad=(0.0, math.nan), gripper_open_fraction=0.5, seq=1, monotonic_s=1.0
        )
    with pytest.raises(ValueError, match="within \\[0, 1\\]"):
        ArmSample(arm_id="arm", q_rad=(0.0, 0.1), gripper_open_fraction=1.2, seq=1, monotonic_s=1.0)

    frame = CameraFrame(
        role="front", jpeg_bytes=b"\xff\xd8\xff", seq=4, monotonic_s=50.0, width=640, height=480
    )
    assert frame.require_fresh(now_s=50.1, max_age_s=0.5) is frame
    with pytest.raises(RuntimeError, match="stale"):
        frame.require_fresh(now_s=51.0, max_age_s=0.5)


def test_session_lease_atomic_command_strict_seq_and_dual_watchdog() -> None:
    clock = [10.0]
    events: list[tuple[str, str]] = []

    mgr = SessionLeaseManager(
        lease_timeout_s=1.0,
        command_timeout_s=0.5,
        monotonic=lambda: clock[0],
        on_command_acquired=lambda sid: events.append(("acquired", sid)),
        on_command_released=lambda sid, reason: events.append(("released", reason)),
    )

    obs = mgr.open(mode=SessionMode.OBSERVE, client_name="viewer")
    cmd = mgr.open(mode=SessionMode.COMMAND, client_name="teleop")

    with pytest.raises(CommandLeaseUnavailableError):
        mgr.open(mode=SessionMode.COMMAND, client_name="rogue")

    # First sequence MUST be 1 (Galaxea wire contract).
    with pytest.raises(CommandSequenceError):
        mgr.execute_command(
            cmd.session_id, sequence=2, sent_monotonic_ns=1_000, dispatch=lambda: "bad"
        )

    assert (
        mgr.execute_command(
            cmd.session_id, sequence=1, sent_monotonic_ns=1_000, dispatch=lambda: "ok1"
        )
        == "ok1"
    )
    # Duplicate timestamp must be rejected (must strictly increase).
    with pytest.raises(CommandSequenceError):
        mgr.execute_command(
            cmd.session_id, sequence=2, sent_monotonic_ns=1_000, dispatch=lambda: "dup"
        )
    assert (
        mgr.execute_command(
            cmd.session_id, sequence=2, sent_monotonic_ns=2_000, dispatch=lambda: "ok2"
        )
        == "ok2"
    )

    # Heartbeat does not extend independent command_timeout_s.
    clock[0] = 10.4
    mgr.heartbeat(cmd.session_id)
    mgr.heartbeat(obs.session_id)
    clock[0] = 10.6
    with pytest.raises(SessionExpiredError):
        mgr.execute_command(
            cmd.session_id, sequence=3, sent_monotonic_ns=3_000, dispatch=lambda: "late"
        )
    assert events[-1] == ("released", "command_timeout")

    # Dispatch error revokes command lease cleanly without committing seq.
    cmd2 = mgr.open(mode=SessionMode.COMMAND, client_name="policy")
    with pytest.raises(RuntimeError, match="bus_fault"):
        mgr.execute_command(
            cmd2.session_id,
            sequence=1,
            sent_monotonic_ns=5_000,
            dispatch=lambda: (_ for _ in ()).throw(RuntimeError("bus_fault")),
        )
    assert events[-1] == ("released", "dispatch_error")
    assert mgr.command_session_id is None
    mgr.shutdown()


def test_session_lease_blocks_reentrant_callbacks_and_latches_fail_closed() -> None:
    mgr_holder: list[SessionLeaseManager] = []
    reentrant_blocked = [False]

    def on_acq(_sid: str) -> None:
        try:
            mgr_holder[0].open(mode=SessionMode.COMMAND, client_name="reentrant")
        except CommandLeaseUnavailableError:
            reentrant_blocked[0] = True

    def on_rel(_sid: str, _reason: str) -> None:
        # Must remain reserved during release callback.
        with pytest.raises(CommandLeaseUnavailableError):
            mgr_holder[0].open(mode=SessionMode.COMMAND, client_name="during-release")
        raise OSError("relay lock failed")

    mgr = SessionLeaseManager(on_command_acquired=on_acq, on_command_released=on_rel)
    mgr_holder.append(mgr)
    cmd = mgr.open(mode=SessionMode.COMMAND, client_name="teleop")
    assert reentrant_blocked[0] is True

    with pytest.raises(FailClosedLeaseError):
        mgr.close_session(cmd.session_id)
    with pytest.raises(FailClosedLeaseError):
        mgr.open(mode=SessionMode.COMMAND, client_name="next")


def test_session_lease_defers_close_during_dispatch_and_rejects_invalid_mode() -> None:
    events: list[str] = []
    mgr = SessionLeaseManager(
        on_command_released=lambda _sid, reason: events.append(f"released:{reason}"),
    )
    with pytest.raises(ValueError, match="SessionMode"):
        mgr.open(mode="observe", client_name="bad")  # type: ignore[arg-type]

    cmd = mgr.open(mode=SessionMode.COMMAND, client_name="teleop")

    def dispatch_while_closing() -> str:
        # Concurrent close while dispatching must defer release until dispatch completes!
        mgr.close_session(cmd.session_id, reason="concurrent_close")
        assert events == []
        with pytest.raises(CommandLeaseUnavailableError):
            mgr.open(mode=SessionMode.COMMAND, client_name="competing")
        return "dispatched"

    assert (
        mgr.execute_command(
            cmd.session_id,
            sequence=1,
            sent_monotonic_ns=1_000,
            dispatch=dispatch_while_closing,
        )
        == "dispatched"
    )
    assert events == ["released:concurrent_close"]
    assert mgr.command_session_id is None


def test_validate_finite_vector_checks_length_type_and_finiteness():
    from embodied_ops.runtime import validate_finite_vector

    assert validate_finite_vector([1, 2.5, -3], expected_len=3, label="q") == (1.0, 2.5, -3.0)
    with pytest.raises(ValueError, match="3 values"):
        validate_finite_vector([1.0, 2.0], expected_len=3)
    with pytest.raises(ValueError, match="finite number"):
        validate_finite_vector([1.0, float("nan"), 0.0], expected_len=3)
    with pytest.raises(ValueError, match="finite number"):
        validate_finite_vector([True, 0.0, 0.0], expected_len=3)


def test_camera_preview_http_server_and_http_camera_reader():
    import json
    import urllib.error
    import urllib.request

    from embodied_ops.runtime import CameraPreviewHttpServer, HttpCameraReader

    class _MemCamera:
        def __init__(self) -> None:
            self.frames: dict[str, CameraFrame] = {}

        def camera_roles(self) -> tuple[str, ...]:
            return ("agent", "wrist")

        def latest_jpeg(self, role: str) -> CameraFrame | None:
            return self.frames.get(role)

    now = [100.0]
    cam = _MemCamera()
    srv = CameraPreviewHttpServer(
        cam,
        host="127.0.0.1",
        port=0,
        max_age_s=0.5,
        mjpeg_fps=20.0,
        role_aliases={"front": "agent"},
        unknown_snapshot_status=404,
        monotonic=lambda: now[0],
    )
    url = srv.start()
    try:
        # Unready -> /healthz returns 503
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"{url}/healthz", timeout=2.0)
        assert exc_info.value.code == 503

        cam.frames["agent"] = CameraFrame(
            role="agent", jpeg_bytes=b"\xff\xd8agent\xff\xd9", seq=7, monotonic_s=99.9
        )
        cam.frames["wrist"] = CameraFrame(
            role="wrist", jpeg_bytes=b"\xff\xd8wrist\xff\xd9", seq=3, monotonic_s=99.95
        )
        srv.notify_frame()

        with urllib.request.urlopen(f"{url}/healthz", timeout=2.0) as resp:
            assert resp.status == 200
            health = json.loads(resp.read().decode("utf-8"))
        assert health["ok"] is True
        assert health["streams"]["agent"]["seq"] == 7

        # Alias front -> agent works via HttpCameraReader and preserves seq + age
        reader = HttpCameraReader(
            url,
            roles=("front", "wrist"),
            role_aliases={"front": "agent"},
            monotonic=lambda: 500.0,
        )
        frame = reader.latest_jpeg("front")
        assert frame is not None
        assert frame.role == "front"
        assert frame.jpeg_bytes == b"\xff\xd8agent\xff\xd9"
        assert frame.seq == 7
        assert abs((500.0 - frame.monotonic_s) - 0.1) < 0.01

        # Unknown role returns configured 404
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"{url}/snapshot/unknown.jpg", timeout=2.0)
        assert exc_info.value.code == 404

        # MJPEG stream yields a multipart frame cleanly
        with urllib.request.urlopen(f"{url}/front.mjpg", timeout=2.0) as resp:
            assert "multipart/x-mixed-replace" in resp.headers.get("Content-Type", "")
            chunk = resp.read(64)
            assert b"--frame" in chunk
            assert b"image/jpeg" in chunk
    finally:
        srv.close()


def test_validate_finite_vector_rejects_mappings_sets_and_overflow():
    from embodied_ops.runtime import validate_finite_vector

    with pytest.raises(ValueError, match="ordered sequence"):
        validate_finite_vector({"a": 1.0, "b": 2.0}, expected_len=2)
    with pytest.raises(ValueError, match="ordered sequence"):
        validate_finite_vector({1.0, 2.0}, expected_len=2)
    with pytest.raises(ValueError, match="finite number"):
        validate_finite_vector([10**400, 0.0], expected_len=2)


def test_camera_preview_hardening_health_error_and_reader_validation():
    import json
    import urllib.error
    import urllib.request

    from embodied_ops.runtime import CameraPreviewHttpServer, HttpCameraReader

    with pytest.raises(ValueError, match="http"):
        HttpCameraReader("ftp://bad", roles=("front",))
    with pytest.raises(ValueError, match="max_bytes"):
        HttpCameraReader("http://127.0.0.1:8088", roles=("front",), max_bytes=0)

    class _EmptyCam:
        def camera_roles(self) -> tuple[str, ...]:
            return ("agent",)

        def latest_jpeg(self, role: str) -> CameraFrame | None:
            return None

    srv = CameraPreviewHttpServer(
        _EmptyCam(),
        host="127.0.0.1",
        port=0,
        health_provider=lambda: {"ok": True, "bad": float("nan")},
    )
    url = srv.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"{url}/healthz", timeout=2.0)
        assert exc_info.value.code == 503
        payload = json.loads(exc_info.value.read().decode("utf-8"))
        assert payload["ok"] is False and payload["reason"] == "HEALTH_ERROR"
    finally:
        srv.close()


def test_camera_preview_rejects_future_timestamp_and_closes_active_mjpeg():
    import urllib.error
    import urllib.request

    from embodied_ops.runtime import CameraPreviewHttpServer, HttpCameraReader

    with pytest.raises(ValueError, match="query"):
        HttpCameraReader("http://127.0.0.1:8088?foo=1", roles=("front",))

    now = [100.0]

    class _Cam:
        def __init__(self) -> None:
            self.frame = CameraFrame(
                role="agent", jpeg_bytes=b"\xff\xd8ok\xff\xd9", seq=1, monotonic_s=99.9
            )

        def camera_roles(self) -> tuple[str, ...]:
            return ("agent",)

        def latest_jpeg(self, role: str) -> CameraFrame | None:
            return self.frame if role == "agent" else None

    cam = _Cam()
    srv = CameraPreviewHttpServer(
        cam, host="127.0.0.1", port=0, max_age_s=0.5, mjpeg_fps=20.0, monotonic=lambda: now[0]
    )
    url = srv.start()
    try:
        # Future-dated frame -> 503 (never 200 without age)
        cam.frame = CameraFrame(
            role="agent", jpeg_bytes=b"\xff\xd8fut\xff\xd9", seq=2, monotonic_s=105.0
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"{url}/snapshot/agent.jpg", timeout=2.0)
        assert exc_info.value.code == 503

        # Valid frame + open an active idle MJPEG connection, then close() must drain cleanly
        cam.frame = CameraFrame(
            role="agent", jpeg_bytes=b"\xff\xd8ok\xff\xd9", seq=3, monotonic_s=99.95
        )
        mjpeg_resp = urllib.request.urlopen(f"{url}/agent.mjpg", timeout=2.0)
        try:
            chunk = mjpeg_resp.read(32)
            assert b"--frame" in chunk
            # Close server while MJPEG client socket is still open & idle
            srv.close(timeout_s=2.0)
        finally:
            mjpeg_resp.close()
    finally:
        srv.close(timeout_s=2.0)


def test_fresh_camera_reader_enforces_age_and_rejects_future():
    from embodied_ops.runtime import FreshCameraReader

    now = [100.0]

    class _Mem:
        def __init__(self) -> None:
            self.f: CameraFrame | None = None

        def camera_roles(self) -> tuple[str, ...]:
            return ("front",)

        def latest_jpeg(self, role: str) -> CameraFrame | None:
            return self.f if role == "front" else None

    mem = _Mem()
    fresh = FreshCameraReader(mem, max_age_s=0.5, monotonic=lambda: now[0])
    assert fresh.camera_roles() == ("front",)
    mem.f = CameraFrame(role="front", jpeg_bytes=b"\xff\xd8a\xff\xd9", seq=1, monotonic_s=99.8)
    assert fresh.latest_jpeg("front") is not None
    mem.f = CameraFrame(role="front", jpeg_bytes=b"\xff\xd8a\xff\xd9", seq=2, monotonic_s=99.0)
    assert fresh.latest_jpeg("front") is None
    mem.f = CameraFrame(role="front", jpeg_bytes=b"\xff\xd8a\xff\xd9", seq=3, monotonic_s=100.5)
    assert fresh.latest_jpeg("front") is None
