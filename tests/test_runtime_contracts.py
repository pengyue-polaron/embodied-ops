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
        joint_names=("arm_joint1", "arm_joint2", "arm_joint3", "arm_joint4", "arm_joint5", "arm_joint6"),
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
            "left": ArmSample(arm_id="left", q_rad=(0.0,) * 7, gripper_open_fraction=0.0, seq=1, monotonic_s=100.00),
            "right": ArmSample(arm_id="right", q_rad=(0.0,) * 7, gripper_open_fraction=1.0, seq=2, monotonic_s=100.08),
        },
    )
    with pytest.raises(RuntimeError, match="skew"):
        snap.validate_freshness(max_age_s=0.2, now_s=100.12, max_pair_skew_s=0.05)
    with pytest.raises(RuntimeError, match="stale"):
        snap.validate_freshness(max_age_s=0.05, now_s=100.12)


def test_arm_sample_and_camera_frame_validation() -> None:
    with pytest.raises(ValueError, match="finite"):
        ArmSample(arm_id="arm", q_rad=(0.0, math.nan), gripper_open_fraction=0.5, seq=1, monotonic_s=1.0)
    with pytest.raises(ValueError, match="within \\[0, 1\\]"):
        ArmSample(arm_id="arm", q_rad=(0.0, 0.1), gripper_open_fraction=1.2, seq=1, monotonic_s=1.0)

    frame = CameraFrame(role="front", jpeg_bytes=b"\xff\xd8\xff", seq=4, monotonic_s=50.0, width=640, height=480)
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
        mgr.execute_command(cmd.session_id, sequence=2, sent_monotonic_ns=1_000, dispatch=lambda: "bad")

    assert mgr.execute_command(cmd.session_id, sequence=1, sent_monotonic_ns=1_000, dispatch=lambda: "ok1") == "ok1"
    # Duplicate timestamp must be rejected (must strictly increase).
    with pytest.raises(CommandSequenceError):
        mgr.execute_command(cmd.session_id, sequence=2, sent_monotonic_ns=1_000, dispatch=lambda: "dup")
    assert mgr.execute_command(cmd.session_id, sequence=2, sent_monotonic_ns=2_000, dispatch=lambda: "ok2") == "ok2"

    # Heartbeat does not extend independent command_timeout_s.
    clock[0] = 10.4
    mgr.heartbeat(cmd.session_id)
    mgr.heartbeat(obs.session_id)
    clock[0] = 10.6
    with pytest.raises(SessionExpiredError):
        mgr.execute_command(cmd.session_id, sequence=3, sent_monotonic_ns=3_000, dispatch=lambda: "late")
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
