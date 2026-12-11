"""Pure, race-free admission and per-invocation cancellation gate for robot skills."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any


class ExecutionState(str, Enum):
    IDLE = "idle"
    ACTIVE = "active"
    CANCELLING = "cancelling"
    CLOSING = "closing"
    CLOSED = "closed"


class SkillBusyError(RuntimeError):
    """Raised when a mutating skill cannot be admitted because another is active."""


class SkillClosedError(RuntimeError):
    """Raised when a skill service is closing or already closed."""


class SkillCancelledError(RuntimeError):
    """Raised inside a skill when its per-invocation cancellation token trips."""


class CancellationToken:
    """Per-invocation cancellation handle backed by a ``threading.Event``."""

    def __init__(self, invocation_id: str) -> None:
        self.invocation_id = invocation_id
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._reason: str = ""

    @property
    def event(self) -> threading.Event:
        """Return the underlying event for backends expecting ``threading.Event``."""
        return self._event

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def cancel(self, reason: str = "stop_requested") -> bool:
        """Signal cancellation once; returns True if this call caused the transition."""
        with self._lock:
            if self._event.is_set():
                return False
            self._reason = reason
            self._event.set()
            return True

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise SkillCancelledError(self.reason or "cancelled")


@dataclass(frozen=True, slots=True)
class CancelOutcome:
    """Distinguishes immediate cancellation signal acknowledgement from idle state."""

    signalled: bool
    was_active: bool
    invocation_id: str | None
    skill_name: str | None
    state: ExecutionState
    stop_generation: int

    def to_dict(self) -> dict[str, object]:
        return {
            "signalled": self.signalled,
            "was_active": self.was_active,
            "invocation_id": self.invocation_id,
            "skill_name": self.skill_name,
            "state": self.state.value,
            "stop_generation": self.stop_generation,
        }


class ExecutionLease:
    """Context manager representing one admitted mutating skill invocation."""

    def __init__(
        self,
        gate: SkillExecutionGate,
        *,
        invocation_id: str,
        skill_name: str,
        token: CancellationToken,
    ) -> None:
        self._gate = gate
        self.invocation_id = invocation_id
        self.skill_name = skill_name
        self.token = token
        self._released = False

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._gate._release(self.invocation_id)

    def __enter__(self) -> ExecutionLease:
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.release()


class SkillExecutionGate:
    """Atomic single-active-mutation gate with non-blocking cancellation & stop epochs.

    ``stop_generation`` increments on every ``cancel_active()`` or ``begin_close()``
    call.  Transports that queue a mutating request can pass the ``expected_stop_generation``
    captured at ingress so any mutation queued *before* a stop is automatically rejected
    as ``SkillCancelledError`` instead of running right after the active call unwinds.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._idle_cv = threading.Condition(self._lock)
        self._state = ExecutionState.IDLE
        self._active_id: str | None = None
        self._active_skill: str | None = None
        self._active_token: CancellationToken | None = None
        self._active_hold_count: int = 0
        self._stop_generation: int = 0

    @property
    def state(self) -> ExecutionState:
        with self._lock:
            return self._state

    @property
    def is_busy(self) -> bool:
        with self._lock:
            return self._active_id is not None

    @property
    def stop_generation(self) -> int:
        with self._lock:
            return self._stop_generation

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "state": self._state.value,
                "busy": self._active_id is not None,
                "active_invocation_id": self._active_id,
                "active_skill": self._active_skill,
                "stop_generation": self._stop_generation,
            }

    def admit(
        self,
        skill_name: str,
        *,
        expected_stop_generation: int | None = None,
    ) -> ExecutionLease:
        """Admit a mutating invocation BEFORE preparation/perception/planning."""
        with self._lock:
            if self._state in (ExecutionState.CLOSING, ExecutionState.CLOSED):
                raise SkillClosedError(f"skill gate is {self._state.value}")
            if (
                expected_stop_generation is not None
                and self._stop_generation != expected_stop_generation
            ):
                raise SkillCancelledError("cancelled by stop before admission")
            if self._state is not ExecutionState.IDLE:
                raise SkillBusyError(
                    f"robot is busy running {self._active_skill!r} ({self._state.value})"
                )
            invocation_id = uuid.uuid4().hex
            token = CancellationToken(invocation_id)
            self._state = ExecutionState.ACTIVE
            self._active_id = invocation_id
            self._active_skill = skill_name
            self._active_token = token
            self._active_hold_count = 1
            return ExecutionLease(
                self,
                invocation_id=invocation_id,
                skill_name=skill_name,
                token=token,
            )

    def run_exclusive(
        self,
        skill_name: str,
        fn: Callable[[CancellationToken], dict[str, Any]],
        *,
        token: CancellationToken | None = None,
        expected_stop_generation: int | None = None,
    ) -> dict[str, Any]:
        """Run one mutating skill body under admission control or reuse an admitted token.

        When ``token`` is supplied, verifies under the gate lock that it matches the
        currently active lease (preventing expired or foreign tokens from bypassing
        admission). Converts admission rejections into canonical error payloads.
        """
        if token is not None:
            with self._lock:
                if self._state in (ExecutionState.CLOSING, ExecutionState.CLOSED):
                    return {
                        "ok": False,
                        "action": skill_name,
                        "reason": "CLOSED",
                        "detail": f"skill gate is {self._state.value}",
                    }
                if (
                    expected_stop_generation is not None
                    and self._stop_generation != expected_stop_generation
                ):
                    return {
                        "ok": False,
                        "action": skill_name,
                        "reason": "CANCELLED",
                        "detail": "cancelled by stop before execution",
                    }
                if token.is_cancelled:
                    return {
                        "ok": False,
                        "action": skill_name,
                        "reason": "CANCELLED",
                        "detail": token.reason or "cancelled before execution",
                    }
                if (
                    self._active_token is not token
                    or self._active_id != token.invocation_id
                    or self._state is not ExecutionState.ACTIVE
                ):
                    return {
                        "ok": False,
                        "action": skill_name,
                        "reason": "BUSY",
                        "detail": "supplied token is not the active execution lease",
                    }
                self._active_hold_count += 1
            try:
                return fn(token)
            finally:
                self._release(token.invocation_id)
        try:
            lease = self.admit(skill_name, expected_stop_generation=expected_stop_generation)
        except SkillBusyError as exc:
            return {"ok": False, "action": skill_name, "reason": "BUSY", "detail": str(exc)}
        except SkillClosedError as exc:
            return {"ok": False, "action": skill_name, "reason": "CLOSED", "detail": str(exc)}
        except SkillCancelledError as exc:
            return {"ok": False, "action": skill_name, "reason": "CANCELLED", "detail": str(exc)}
        with lease:
            return fn(lease.token)

    def cancel_active(self, reason: str = "stop_requested") -> CancelOutcome:
        """Signal the active invocation to cancel without blocking on execution."""
        with self._lock:
            self._stop_generation += 1
            gen = self._stop_generation
            if self._active_id is None or self._active_token is None:
                return CancelOutcome(
                    signalled=False,
                    was_active=False,
                    invocation_id=None,
                    skill_name=None,
                    state=self._state,
                    stop_generation=gen,
                )
            signalled = self._active_token.cancel(reason)
            if self._state is ExecutionState.ACTIVE:
                self._state = ExecutionState.CANCELLING
            return CancelOutcome(
                signalled=signalled,
                was_active=True,
                invocation_id=self._active_id,
                skill_name=self._active_skill,
                state=self._state,
                stop_generation=gen,
            )

    def begin_close(self, reason: str = "service_closing") -> CancelOutcome:
        """Reject new admissions and cancel any in-flight invocation."""
        with self._lock:
            self._stop_generation += 1
            gen = self._stop_generation
            if self._state is ExecutionState.CLOSED:
                return CancelOutcome(False, False, None, None, ExecutionState.CLOSED, gen)
            if self._active_id is None or self._active_token is None:
                self._state = ExecutionState.CLOSED
                self._idle_cv.notify_all()
                return CancelOutcome(False, False, None, None, ExecutionState.CLOSED, gen)
            self._state = ExecutionState.CLOSING
            signalled = self._active_token.cancel(reason)
            return CancelOutcome(
                signalled=signalled,
                was_active=True,
                invocation_id=self._active_id,
                skill_name=self._active_skill,
                state=self._state,
                stop_generation=gen,
            )

    def wait_until_idle(self, timeout_s: float | None = None) -> bool:
        """Wait until no mutating invocation is active."""
        with self._lock:
            if self._active_id is None:
                return True
            return self._idle_cv.wait_for(lambda: self._active_id is None, timeout=timeout_s)

    def _release(self, invocation_id: str) -> None:
        with self._lock:
            if self._active_id != invocation_id:
                return
            self._active_hold_count = max(0, self._active_hold_count - 1)
            if self._active_hold_count > 0:
                return
            self._active_id = None
            self._active_skill = None
            self._active_token = None
            if self._state is ExecutionState.CLOSING:
                self._state = ExecutionState.CLOSED
            else:
                self._state = ExecutionState.IDLE
            self._idle_cv.notify_all()
