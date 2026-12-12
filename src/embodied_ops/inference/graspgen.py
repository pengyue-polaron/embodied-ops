"""Pure-stdlib GraspGen grasp candidate primitives and 4x4 SE(3) helpers.

Runtimes own camera capture, IK, collision checks, and physical gripper execution;
this module shares only the geometry and candidate selection primitives common
across robots.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

Matrix4x4 = tuple[
    tuple[float, float, float, float],
    tuple[float, float, float, float],
    tuple[float, float, float, float],
    tuple[float, float, float, float],
]


def _normalize_quat_wxyz(quat: Sequence[float]) -> tuple[float, float, float, float]:
    if len(quat) != 4:
        raise ValueError("quaternion must have 4 elements (w, x, y, z)")
    w, x, y, z = (float(v) for v in quat)
    norm = math.hypot(w, x, y, z)
    if not math.isfinite(norm) or norm < 1e-9:
        raise ValueError("quaternion norm must be finite and non-zero")
    return (w / norm, x / norm, y / norm, z / norm)


def pose_to_matrix(
    position_m: Sequence[float],
    quat_wxyz: Sequence[float],
) -> Matrix4x4:
    """Convert a 3D position and ``wxyz`` unit quaternion into a 4x4 homogeneous matrix."""
    if len(position_m) != 3:
        raise ValueError("position_m must have 3 elements")
    tx, ty, tz = (float(v) for v in position_m)
    w, x, y, z = _normalize_quat_wxyz(quat_wxyz)
    return (
        (1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - w * z), 2.0 * (x * z + w * y), tx),
        (2.0 * (x * y + w * z), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - w * x), ty),
        (2.0 * (x * z - w * y), 2.0 * (y * z + w * x), 1.0 - 2.0 * (x * x + y * y), tz),
        (0.0, 0.0, 0.0, 1.0),
    )


def matrix_to_pose(
    matrix: Sequence[Sequence[float]],
) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
    """Extract ``(position_m, quat_wxyz)`` from a 4x4 rigid transform matrix."""
    if len(matrix) != 4 or any(len(row) != 4 for row in matrix):
        raise ValueError("matrix must be 4x4")
    r00, r01, r02, tx = (float(v) for v in matrix[0])
    r10, r11, r12, ty = (float(v) for v in matrix[1])
    r20, r21, r22, tz = (float(v) for v in matrix[2])
    trace = r00 + r11 + r22
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * s
        x = (r21 - r12) / s
        y = (r02 - r20) / s
        z = (r10 - r01) / s
    elif r00 > r11 and r00 > r22:
        s = math.sqrt(max(1e-12, 1.0 + r00 - r11 - r22)) * 2.0
        w = (r21 - r12) / s
        x = 0.25 * s
        y = (r01 + r10) / s
        z = (r02 + r20) / s
    elif r11 > r22:
        s = math.sqrt(max(1e-12, 1.0 + r11 - r00 - r22)) * 2.0
        w = (r02 - r20) / s
        x = (r01 + r10) / s
        y = 0.25 * s
        z = (r12 + r21) / s
    else:
        s = math.sqrt(max(1e-12, 1.0 + r22 - r00 - r11)) * 2.0
        w = (r10 - r01) / s
        x = (r02 + r20) / s
        y = (r12 + r21) / s
        z = 0.25 * s
    return (tx, ty, tz), _normalize_quat_wxyz((w, x, y, z))


def compose_4x4(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> Matrix4x4:
    """Multiply two 4x4 matrices ``a @ b``."""
    return tuple(
        tuple(sum(float(a[r][k]) * float(b[k][c]) for k in range(4)) for c in range(4))
        for r in range(4)
    )  # type: ignore[return-value]


def transform_pose_4x4(
    t_dst_src: Sequence[Sequence[float]],
    position_m: Sequence[float],
    quat_wxyz: Sequence[float],
) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
    """Transform a pose from ``src`` frame into ``dst`` frame via 4x4 matrix ``t_dst_src``."""
    return matrix_to_pose(compose_4x4(t_dst_src, pose_to_matrix(position_m, quat_wxyz)))


def derive_pre_grasp_pose(
    position_m: Sequence[float],
    quat_wxyz: Sequence[float],
    *,
    standoff_m: float = 0.08,
    approach_axis: Sequence[float] = (0.0, 0.0, 1.0),
) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
    """Step back by ``standoff_m`` along the grasp pose's local ``approach_axis``."""
    if len(approach_axis) != 3:
        raise ValueError("approach_axis must have 3 elements")
    ax, ay, az = (float(v) for v in approach_axis)
    norm = math.hypot(ax, ay, az)
    if not math.isfinite(norm) or norm < 1e-9:
        raise ValueError("approach_axis must be finite and non-zero")
    ax, ay, az = ax / norm, ay / norm, az / norm
    mat = pose_to_matrix(position_m, quat_wxyz)
    dx = mat[0][0] * ax + mat[0][1] * ay + mat[0][2] * az
    dy = mat[1][0] * ax + mat[1][1] * ay + mat[1][2] * az
    dz = mat[2][0] * ax + mat[2][1] * ay + mat[2][2] * az
    d = float(standoff_m)
    pre_pos = (mat[0][3] - d * dx, mat[1][3] - d * dy, mat[2][3] - d * dz)
    return pre_pos, _normalize_quat_wxyz(quat_wxyz)


@dataclass(frozen=True, slots=True)
class GraspCandidate:
    """Robot-agnostic 6-DoF grasp pose candidate."""

    position_m: tuple[float, float, float]
    quat_wxyz: tuple[float, float, float, float]
    score: float
    width_m: float | None = None
    frame: str = "camera"
    metadata: dict[str, Any] = field(default_factory=dict)
    candidate_id: str | None = None

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        default_id: str | None = None,
        default_frame: str = "camera",
    ) -> GraspCandidate:
        """Read a candidate from a runtime or GraspGen-X response."""
        position = data["position_m"] if "position_m" in data else data["position"]
        x, y, z = map(float, position)
        if not all(math.isfinite(v) for v in (x, y, z)):
            raise ValueError("position_m must be finite")
        width = data.get("width_m")
        return cls(
            position_m=(x, y, z),
            quat_wxyz=_normalize_quat_wxyz(data["quat_wxyz"]),
            score=float(data["score"]),
            width_m=None if width is None else float(width),
            frame=data.get("frame", default_frame),
            metadata=dict(data.get("metadata", {})),
            candidate_id=data.get("candidate_id") or default_id,
        )

    @classmethod
    def from_matrix(
        cls,
        matrix: Sequence[Sequence[float]],
        *,
        score: float,
        width_m: float | None = None,
        frame: str = "camera",
        metadata: dict[str, Any] | None = None,
        candidate_id: str | None = None,
    ) -> GraspCandidate:
        pos, quat = matrix_to_pose(matrix)
        return cls(
            position_m=pos,
            quat_wxyz=quat,
            score=float(score),
            width_m=None if width_m is None else float(width_m),
            frame=frame,
            metadata=dict(metadata or {}),
            candidate_id=candidate_id,
        )

    def transformed(
        self,
        t_dst_src: Sequence[Sequence[float]],
        *,
        frame: str = "base",
    ) -> GraspCandidate:
        pos, quat = transform_pose_4x4(t_dst_src, self.position_m, self.quat_wxyz)
        return GraspCandidate(
            position_m=pos,
            quat_wxyz=quat,
            score=self.score,
            width_m=self.width_m,
            frame=frame,
            metadata=dict(self.metadata),
            candidate_id=self.candidate_id,
        )

    def pre_grasp(
        self,
        *,
        standoff_m: float = 0.08,
        approach_axis: Sequence[float] = (0.0, 0.0, 1.0),
    ) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
        return derive_pre_grasp_pose(
            self.position_m,
            self.quat_wxyz,
            standoff_m=standoff_m,
            approach_axis=approach_axis,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "position_m": [round(v, 5) for v in self.position_m],
            "quat_wxyz": [round(v, 6) for v in self.quat_wxyz],
            "score": round(self.score, 5),
            "width_m": None if self.width_m is None else round(self.width_m, 4),
            "frame": self.frame,
            "metadata": dict(self.metadata),
        }


def filter_and_rank_grasps(
    candidates: Iterable[GraspCandidate],
    *,
    min_score: float = 0.0,
    workspace_bounds: tuple[tuple[float, float], tuple[float, float], tuple[float, float]]
    | None = None,
    max_results: int | None = None,
) -> list[GraspCandidate]:
    """Filter grasp candidates by score and optional XYZ workspace bounds, sorted best-first."""
    kept: list[GraspCandidate] = []
    for item in candidates:
        if not math.isfinite(item.score) or item.score < min_score:
            continue
        if workspace_bounds is not None:
            (x_lo, x_hi), (y_lo, y_hi), (z_lo, z_hi) = workspace_bounds
            x, y, z = item.position_m
            if not (x_lo <= x <= x_hi and y_lo <= y <= y_hi and z_lo <= z <= z_hi):
                continue
        kept.append(item)
    kept.sort(key=lambda item: item.score, reverse=True)
    if max_results is not None:
        return kept[: max(0, int(max_results))]
    return kept


__all__ = [
    "GraspCandidate",
    "Matrix4x4",
    "compose_4x4",
    "derive_pre_grasp_pose",
    "filter_and_rank_grasps",
    "matrix_to_pose",
    "pose_to_matrix",
    "transform_pose_4x4",
]
