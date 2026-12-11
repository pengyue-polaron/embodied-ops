"""Hardware-independent camera frame and freshness contracts for local runtimes."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..collection import require_fresh_sample


def _is_valid_role_segment(role: str) -> bool:
    if not isinstance(role, str) or not role:
        return False
    if role in (".", "..") or "/" in role or "\\" in role or any(ch.isspace() for ch in role):
        return False
    return True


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


class FreshCameraReader:
    """Wrapper enforcing a strict ``0 <= age <= max_age_s`` bound on any ``CameraReader``."""

    def __init__(
        self,
        inner: CameraReader,
        *,
        max_age_s: float,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_age_s <= 0 or not math.isfinite(max_age_s):
            raise ValueError("max_age_s must be positive and finite")
        self._inner = inner
        self.max_age_s = float(max_age_s)
        self._monotonic = monotonic

    def camera_roles(self) -> tuple[str, ...]:
        return self._inner.camera_roles()

    def latest_jpeg(self, role: str) -> CameraFrame | None:
        frame = self._inner.latest_jpeg(role)
        if frame is None:
            return None
        age = float(self._monotonic()) - float(frame.monotonic_s)
        if not math.isfinite(age) or age < 0.0 or age > self.max_age_s:
            return None
        return frame
