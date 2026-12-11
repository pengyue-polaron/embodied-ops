"""Hardware-independent camera frame contracts for local runtimes."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..collection import require_fresh_sample


@dataclass(frozen=True, slots=True)
class CameraFrame:
    """One encoded camera frame with local monotonic capture timestamp."""

    role: str
    jpeg_bytes: bytes
    seq: int
    monotonic_s: float
    width: int | None = None
    height: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.role, str) or not self.role.strip():
            raise ValueError("camera frame role must be non-empty text")
        if not isinstance(self.jpeg_bytes, bytes) or not self.jpeg_bytes:
            raise ValueError("camera frame jpeg_bytes must be non-empty bytes")
        if isinstance(self.seq, bool) or not isinstance(self.seq, int) or self.seq < 0:
            raise ValueError("camera frame seq must be a non-negative integer")
        if (
            isinstance(self.monotonic_s, bool)
            or not isinstance(self.monotonic_s, (int, float))
            or not math.isfinite(float(self.monotonic_s))
        ):
            raise ValueError("camera frame monotonic_s must be finite")
        for label, dim in (("width", self.width), ("height", self.height)):
            if dim is not None and (isinstance(dim, bool) or not isinstance(dim, int) or dim <= 0):
                raise ValueError(f"camera frame {label} must be a positive integer")

    def require_fresh(self, *, now_s: float, max_age_s: float) -> CameraFrame:
        return require_fresh_sample(
            self,
            label=f"camera:{self.role}",
            now_s=now_s,
            max_age_s=max_age_s,
        )


@runtime_checkable
class CameraReader(Protocol):
    """Minimal read-only camera snapshot interface shared by skills and previews."""

    def camera_roles(self) -> tuple[str, ...]: ...

    def latest_jpeg(self, role: str) -> CameraFrame | None: ...
