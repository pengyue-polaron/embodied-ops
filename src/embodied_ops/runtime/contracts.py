"""Hardware-independent runtime contracts for single-arm and multi-arm robots."""

from __future__ import annotations

import math
import numbers
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

from ..collection import require_fresh_sample, require_pair_skew

RUNTIME_SNAPSHOT_SCHEMA = "embodied.robot_snapshot/v1"


def _require_non_empty_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be non-empty text")
    return value


def _require_finite_float(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError(f"{label} must be a finite number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not math.isfinite(result):
        raise ValueError(f"{label} must be a finite number")
    return result


def _require_non_negative_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} must be a non-negative integer")
    return value


def _require_finite_tuple(values: object, label: str) -> tuple[float, ...]:
    if not isinstance(values, (tuple, list)):
        raise ValueError(f"{label} must be a sequence of finite numbers")
    return tuple(_require_finite_float(item, f"{label}[{idx}]") for idx, item in enumerate(values))


def validate_finite_vector(
    values: object,
    *,
    expected_len: int,
    label: str = "vector",
) -> tuple[float, ...]:
    """Validate fixed-length ordered sequence of finite real numbers (rejecting sets/mappings/bools)."""
    if isinstance(expected_len, bool) or not isinstance(expected_len, int) or expected_len <= 0:
        raise ValueError("expected_len must be a positive integer")
    if isinstance(values, (str, bytes, bytearray, Mapping, set, frozenset)):
        raise ValueError(f"{label} must be an ordered sequence of {expected_len} finite numbers")
    try:
        seq = tuple(values)  # type: ignore[arg-type]
    except TypeError as exc:
        raise ValueError(
            f"{label} must be an ordered sequence of {expected_len} finite numbers"
        ) from exc
    if len(seq) != expected_len:
        raise ValueError(f"{label} must have {expected_len} values, got {len(seq)}")
    return tuple(_require_finite_float(item, f"{label}[{idx}]") for idx, item in enumerate(seq))


@dataclass(frozen=True, slots=True)
class ArmSpec:
    """Static specification for one named kinematic arm."""

    arm_id: str
    joint_names: tuple[str, ...]
    lower_limits_rad: tuple[float, ...] | None = None
    upper_limits_rad: tuple[float, ...] | None = None
    has_gripper: bool = True
    gripper_binary: bool = False

    def __post_init__(self) -> None:
        _require_non_empty_text(self.arm_id, "arm_id")
        if not isinstance(self.joint_names, (tuple, list)) or not self.joint_names:
            raise ValueError("joint_names must be a non-empty sequence of names")
        names = tuple(_require_non_empty_text(name, "joint name") for name in self.joint_names)
        if len(set(names)) != len(names):
            raise ValueError(f"duplicate joint name in arm {self.arm_id!r}")
        object.__setattr__(self, "joint_names", names)

        dof = len(names)
        if (self.lower_limits_rad is None) != (self.upper_limits_rad is None):
            raise ValueError("lower_limits_rad and upper_limits_rad must both be set or both None")
        if self.lower_limits_rad is not None and self.upper_limits_rad is not None:
            lower = _require_finite_tuple(self.lower_limits_rad, "lower_limits_rad")
            upper = _require_finite_tuple(self.upper_limits_rad, "upper_limits_rad")
            if len(lower) != dof or len(upper) != dof:
                raise ValueError(
                    f"joint limit lengths ({len(lower)}, {len(upper)}) must match dof {dof}"
                )
            for idx, (lo, hi) in enumerate(zip(lower, upper)):
                if lo >= hi:
                    raise ValueError(
                        f"lower limit must be strictly less than upper limit for {names[idx]!r}"
                    )
            object.__setattr__(self, "lower_limits_rad", lower)
            object.__setattr__(self, "upper_limits_rad", upper)

    @property
    def dof(self) -> int:
        return len(self.joint_names)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "arm_id": self.arm_id,
            "joint_names": list(self.joint_names),
            "dof": self.dof,
            "has_gripper": self.has_gripper,
            "gripper_binary": self.gripper_binary,
        }
        if self.lower_limits_rad is not None and self.upper_limits_rad is not None:
            payload["lower_limits_rad"] = list(self.lower_limits_rad)
            payload["upper_limits_rad"] = list(self.upper_limits_rad)
        return payload


@dataclass(frozen=True, slots=True)
class ArmSample:
    """One measured or simulated state sample for a single named arm.

    Joint angles are always expressed in radians in the order declared by the
    matching ``ArmSpec``.  Gripper feedback uses a normalized ``[0.0, 1.0]``
    open fraction (``0.0`` closed, ``1.0`` open) or ``None`` when calibrated
    feedback is unavailable.
    """

    arm_id: str
    q_rad: tuple[float, ...]
    gripper_open_fraction: float | None
    seq: int
    monotonic_s: float
    frame_time_s: float | None = None
    tcp_position_m: tuple[float, float, float] | None = None
    tcp_quat_wxyz: tuple[float, float, float, float] | None = None
    ft_wrench_n: tuple[float, float, float] | None = None

    def __post_init__(self) -> None:
        _require_non_empty_text(self.arm_id, "arm_id")
        if not isinstance(self.q_rad, (tuple, list)) or not self.q_rad:
            raise ValueError("q_rad must be a non-empty sequence of finite floats")
        object.__setattr__(self, "q_rad", _require_finite_tuple(self.q_rad, "q_rad"))
        if self.gripper_open_fraction is not None:
            grip = _require_finite_float(self.gripper_open_fraction, "gripper_open_fraction")
            if not 0.0 <= grip <= 1.0:
                raise ValueError(f"gripper_open_fraction must be within [0, 1], got {grip}")
            object.__setattr__(self, "gripper_open_fraction", grip)
        _require_non_negative_int(self.seq, "seq")
        object.__setattr__(
            self, "monotonic_s", _require_finite_float(self.monotonic_s, "monotonic_s")
        )
        if self.frame_time_s is not None:
            object.__setattr__(
                self, "frame_time_s", _require_finite_float(self.frame_time_s, "frame_time_s")
            )
        if self.tcp_position_m is not None:
            pos = _require_finite_tuple(self.tcp_position_m, "tcp_position_m")
            if len(pos) != 3:
                raise ValueError("tcp_position_m must have length 3")
            object.__setattr__(self, "tcp_position_m", pos)
        if self.tcp_quat_wxyz is not None:
            quat = _require_finite_tuple(self.tcp_quat_wxyz, "tcp_quat_wxyz")
            if len(quat) != 4:
                raise ValueError("tcp_quat_wxyz must have length 4")
            if math.sqrt(sum(v * v for v in quat)) < 1e-6:
                raise ValueError("tcp_quat_wxyz must have non-zero norm")
            object.__setattr__(self, "tcp_quat_wxyz", quat)
        if self.ft_wrench_n is not None:
            ft = _require_finite_tuple(self.ft_wrench_n, "ft_wrench_n")
            if len(ft) != 3:
                raise ValueError("ft_wrench_n must have length 3")
            object.__setattr__(self, "ft_wrench_n", ft)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "arm_id": self.arm_id,
            "q_rad": [round(v, 6) for v in self.q_rad],
            "q_deg": [round(math.degrees(v), 3) for v in self.q_rad],
            "gripper_open_fraction": (
                None if self.gripper_open_fraction is None else round(self.gripper_open_fraction, 4)
            ),
            "seq": self.seq,
            "monotonic_s": round(self.monotonic_s, 6),
        }
        if self.frame_time_s is not None:
            payload["frame_time_s"] = round(self.frame_time_s, 6)
        if self.tcp_position_m is not None:
            payload["tcp_position_m"] = [round(v, 5) for v in self.tcp_position_m]
        if self.tcp_quat_wxyz is not None:
            payload["tcp_quat_wxyz"] = [round(v, 6) for v in self.tcp_quat_wxyz]
        if self.ft_wrench_n is not None:
            payload["ft_wrench_n"] = [round(v, 4) for v in self.ft_wrench_n]
        return payload


@dataclass(frozen=True, slots=True)
class JointGroupSpec:
    """Static specification for any named kinematic group (arm, dexterous hand, torso)."""

    group_id: str
    joint_names: tuple[str, ...]
    unit: str = "rad"
    lower_limits: tuple[float, ...] | None = None
    upper_limits: tuple[float, ...] | None = None

    def __post_init__(self) -> None:
        _require_non_empty_text(self.group_id, "group_id")
        _require_non_empty_text(self.unit, "unit")
        if not isinstance(self.joint_names, (tuple, list)) or not self.joint_names:
            raise ValueError("joint_names must be a non-empty sequence of names")
        names = tuple(_require_non_empty_text(name, "joint name") for name in self.joint_names)
        if len(set(names)) != len(names):
            raise ValueError(f"duplicate joint name in group {self.group_id!r}")
        object.__setattr__(self, "joint_names", names)
        dof = len(names)
        if (self.lower_limits is None) != (self.upper_limits is None):
            raise ValueError("lower_limits and upper_limits must both be set or both None")
        if self.lower_limits is not None and self.upper_limits is not None:
            lower = _require_finite_tuple(self.lower_limits, "lower_limits")
            upper = _require_finite_tuple(self.upper_limits, "upper_limits")
            if len(lower) != dof or len(upper) != dof:
                raise ValueError(
                    f"joint limit lengths ({len(lower)}, {len(upper)}) must match dof {dof}"
                )
            for idx, (lo, hi) in enumerate(zip(lower, upper)):
                if lo >= hi:
                    raise ValueError(
                        f"lower limit must be strictly less than upper limit for {names[idx]!r}"
                    )
            object.__setattr__(self, "lower_limits", lower)
            object.__setattr__(self, "upper_limits", upper)

    @property
    def dof(self) -> int:
        return len(self.joint_names)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "group_id": self.group_id,
            "joint_names": list(self.joint_names),
            "dof": self.dof,
            "unit": self.unit,
        }
        if self.lower_limits is not None and self.upper_limits is not None:
            payload["lower_limits"] = list(self.lower_limits)
            payload["upper_limits"] = list(self.upper_limits)
        return payload


@dataclass(frozen=True, slots=True)
class JointGroupSample:
    """One measured or simulated state sample for a named joint group."""

    group_id: str
    positions: tuple[float, ...]
    seq: int
    monotonic_s: float
    frame_time_s: float | None = None

    def __post_init__(self) -> None:
        _require_non_empty_text(self.group_id, "group_id")
        if not isinstance(self.positions, (tuple, list)) or not self.positions:
            raise ValueError("positions must be a non-empty sequence of finite floats")
        object.__setattr__(self, "positions", _require_finite_tuple(self.positions, "positions"))
        _require_non_negative_int(self.seq, "seq")
        object.__setattr__(
            self, "monotonic_s", _require_finite_float(self.monotonic_s, "monotonic_s")
        )
        if self.frame_time_s is not None:
            object.__setattr__(
                self, "frame_time_s", _require_finite_float(self.frame_time_s, "frame_time_s")
            )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "group_id": self.group_id,
            "positions": [round(v, 6) for v in self.positions],
            "seq": self.seq,
            "monotonic_s": round(self.monotonic_s, 6),
        }
        if self.frame_time_s is not None:
            payload["frame_time_s"] = round(self.frame_time_s, 6)
        return payload


@dataclass(frozen=True, slots=True)
class RobotSnapshot:
    """Multi-arm robot state snapshot with per-arm timestamps preserved."""

    robot_id: str
    mode: str
    arms: Mapping[str, ArmSample]
    live: bool = True
    groups: Mapping[str, JointGroupSample] = field(default_factory=dict)
    contacts: tuple[dict[str, Any], ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = RUNTIME_SNAPSHOT_SCHEMA

    def __post_init__(self) -> None:
        _require_non_empty_text(self.robot_id, "robot_id")
        _require_non_empty_text(self.mode, "mode")
        if not isinstance(self.arms, Mapping) or not self.arms:
            raise ValueError("arms must be a non-empty mapping of arm_id -> ArmSample")
        normalized: dict[str, ArmSample] = {}
        for key, sample in self.arms.items():
            if not isinstance(sample, ArmSample):
                raise ValueError(f"arms[{key!r}] must be an ArmSample")
            if key != sample.arm_id:
                raise ValueError(f"arms key {key!r} does not match sample.arm_id {sample.arm_id!r}")
            normalized[key] = sample
        object.__setattr__(self, "arms", MappingProxyType(normalized))
        norm_groups: dict[str, JointGroupSample] = {}
        for key, sample in self.groups.items():
            if not isinstance(sample, JointGroupSample):
                raise ValueError(f"groups[{key!r}] must be a JointGroupSample")
            if key != sample.group_id:
                raise ValueError(
                    f"groups key {key!r} does not match sample.group_id {sample.group_id!r}"
                )
            norm_groups[key] = sample
        object.__setattr__(self, "groups", MappingProxyType(norm_groups))
        object.__setattr__(self, "contacts", tuple(self.contacts))

    def arm(self, arm_id: str) -> ArmSample:
        if arm_id not in self.arms:
            valid = ", ".join(sorted(self.arms))
            raise KeyError(f"unknown arm_id {arm_id!r}; available: {valid}")
        return self.arms[arm_id]

    def validate_against_specs(
        self,
        specs: Iterable[ArmSpec],
        *,
        require_live: bool = True,
    ) -> None:
        """Verify arm IDs, DOF, gripper presence, and live flag against declared specs."""
        if require_live and not self.live:
            raise RuntimeError(f"robot {self.robot_id!r} snapshot is not live")
        spec_map: dict[str, ArmSpec] = {}
        for spec in specs:
            if spec.arm_id in spec_map:
                raise ValueError(f"duplicate arm spec for {spec.arm_id!r}")
            spec_map[spec.arm_id] = spec
        if set(spec_map) != set(self.arms):
            raise ValueError(
                f"snapshot arm IDs {sorted(self.arms)} do not match specs {sorted(spec_map)}"
            )
        for arm_id, spec in spec_map.items():
            sample = self.arms[arm_id]
            if len(sample.q_rad) != spec.dof:
                raise ValueError(
                    f"arm {arm_id!r} has {len(sample.q_rad)} joints, expected {spec.dof}"
                )
            if not spec.has_gripper and sample.gripper_open_fraction is not None:
                raise ValueError(
                    f"arm {arm_id!r} declares has_gripper=False but reported gripper_open_fraction"
                )

    def validate_freshness(
        self,
        *,
        max_age_s: float,
        now_s: float | None = None,
        max_pair_skew_s: float | None = None,
        require_live: bool = True,
    ) -> None:
        """Verify snapshot is live, every arm is fresh, and multi-arm pairs are synchronized."""
        if require_live and not self.live:
            raise RuntimeError(f"robot {self.robot_id!r} snapshot is not live")
        now = time.monotonic() if now_s is None else _require_finite_float(now_s, "now_s")
        arm_list = list(self.arms.values())
        for sample in arm_list:
            require_fresh_sample(
                sample, label=f"arm:{sample.arm_id}", now_s=now, max_age_s=max_age_s
            )
        if max_pair_skew_s is not None and len(arm_list) > 1:
            for idx in range(len(arm_list)):
                for other_idx in range(idx + 1, len(arm_list)):
                    require_pair_skew(
                        arm_list[idx],
                        arm_list[other_idx],
                        left_label=f"arm:{arm_list[idx].arm_id}",
                        right_label=f"arm:{arm_list[other_idx].arm_id}",
                        max_skew_s=max_pair_skew_s,
                    )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "robot_id": self.robot_id,
            "mode": self.mode,
            "live": self.live,
            "arms": {arm_id: sample.to_dict() for arm_id, sample in self.arms.items()},
            "contacts": list(self.contacts),
            "metadata": dict(self.metadata),
        }
        if self.groups:
            payload["groups"] = {
                group_id: sample.to_dict() for group_id, sample in self.groups.items()
            }
        return payload


@runtime_checkable
class StateReader(Protocol):
    """Read-only interface implemented by DryRun, Sim, and Real robot adapters."""

    def arm_specs(self) -> tuple[ArmSpec, ...]: ...

    def snapshot(self) -> RobotSnapshot: ...
