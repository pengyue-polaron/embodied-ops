"""Hardware-independent inference endpoint and joint-action contracts."""

from __future__ import annotations

import math
from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

VALID_INFERENCE_PROTOCOLS = frozenset({"http", "https", "ws", "wss"})


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be a finite number")
    return result


@dataclass(frozen=True, slots=True)
class InferenceEndpoint:
    """Resolved inference service endpoint with explicit protocol and model identity."""

    url: str
    protocol: str
    model_id: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.url, str) or not self.url.strip():
            raise ValueError("endpoint url must be non-empty text")
        if self.protocol not in VALID_INFERENCE_PROTOCOLS:
            valid = ", ".join(sorted(VALID_INFERENCE_PROTOCOLS))
            raise ValueError(f"unsupported protocol {self.protocol!r}; expected one of: {valid}")
        if not isinstance(self.model_id, str) or not self.model_id.strip():
            raise ValueError("endpoint model_id must be non-empty text")

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "protocol": self.protocol,
            "model_id": self.model_id,
            "metadata": dict(self.metadata),
        }


@runtime_checkable
class InferenceProvider(Protocol):
    """Acquires a verified inference endpoint scoped to a context manager."""

    def acquire(self, profile_id: str) -> AbstractContextManager[InferenceEndpoint]: ...


class JointActionContract:
    """Shared joint-space chunk-relative and gripper-normalization transforms.

    Matches the Galaxea A1 / ERIC joint-space policy default and OpenArm joint
    policies: chunk-relative targets subtract the measured joint reference at
    prediction start, and add the exact same reference back during inference
    while leaving gripper channels untouched.
    """

    @staticmethod
    def to_relative_chunk(
        reference_q: Sequence[float],
        absolute_chunk: Sequence[Sequence[float]],
    ) -> tuple[tuple[float, ...], ...]:
        ref = tuple(_finite(v, f"reference_q[{i}]") for i, v in enumerate(reference_q))
        if not ref:
            raise ValueError("reference_q must be non-empty")
        dof = len(ref)
        out: list[tuple[float, ...]] = []
        for step_idx, step in enumerate(absolute_chunk):
            if len(step) != dof:
                raise ValueError(
                    f"chunk step {step_idx} has length {len(step)}, expected {dof}"
                )
            out.append(
                tuple(
                    _finite(val, f"chunk[{step_idx}][{j}]") - ref[j]
                    for j, val in enumerate(step)
                )
            )
        return tuple(out)

    @staticmethod
    def to_absolute_chunk(
        reference_q: Sequence[float],
        relative_chunk: Sequence[Sequence[float]],
    ) -> tuple[tuple[float, ...], ...]:
        ref = tuple(_finite(v, f"reference_q[{i}]") for i, v in enumerate(reference_q))
        if not ref:
            raise ValueError("reference_q must be non-empty")
        dof = len(ref)
        out: list[tuple[float, ...]] = []
        for step_idx, step in enumerate(relative_chunk):
            if len(step) != dof:
                raise ValueError(
                    f"chunk step {step_idx} has length {len(step)}, expected {dof}"
                )
            out.append(
                tuple(
                    ref[j] + _finite(val, f"chunk[{step_idx}][{j}]")
                    for j, val in enumerate(step)
                )
            )
        return tuple(out)

    @staticmethod
    def normalize_gripper(
        value: float,
        *,
        min_value: float,
        max_value: float,
        clamp: bool = False,
    ) -> float:
        v = _finite(value, "gripper value")
        lo = _finite(min_value, "min_value")
        hi = _finite(max_value, "max_value")
        if lo >= hi:
            raise ValueError(f"min_value ({lo}) must be strictly less than max_value ({hi})")
        frac = (v - lo) / (hi - lo)
        if clamp:
            return max(0.0, min(1.0, frac))
        if not 0.0 <= frac <= 1.0:
            raise ValueError(f"gripper value {v} is outside [{lo}, {hi}]")
        return frac

    @staticmethod
    def denormalize_gripper(
        open_fraction: float,
        *,
        min_value: float,
        max_value: float,
    ) -> float:
        frac = _finite(open_fraction, "open_fraction")
        lo = _finite(min_value, "min_value")
        hi = _finite(max_value, "max_value")
        if lo >= hi:
            raise ValueError(f"min_value ({lo}) must be strictly less than max_value ({hi})")
        if not 0.0 <= frac <= 1.0:
            raise ValueError(f"open_fraction {frac} must be within [0, 1]")
        return lo + frac * (hi - lo)
