"""Pure, fail-closed session and atomic command-lease coordinator.

Key invariants:
  - Multiple ``OBSERVE`` sessions coexist without command authority.
  - At most one ``COMMAND`` session holds write authority at any time.
  - Explicit slot states (``free | acquiring | held | dispatching | releasing``)
    guarantee that:
      * lifecycle callbacks (acquire / release) execute OUTSIDE ``self._lock``
        while the command slot stays reserved (no re-entrant double grant, no deadlock);
      * concurrent ``close_session()``, ``expire_stale()``, or ``shutdown()`` during
        ``execute_command()`` defer release until dispatch completes, so a new owner
        can NEVER be granted before the old dispatch finishes and releases;
      * ``execute_command()`` checks contiguous sequence starting at 1 and strictly
        increasing ``sent_monotonic_ns``, commits bookkeeping ONLY on success, and
        revokes the command lease on error.
"""

from __future__ import annotations

import builtins
import math
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Literal, TypeVar

T = TypeVar("T")
_BASE_EXC_GROUP = getattr(builtins, "BaseExceptionGroup", ())


class SessionMode(str, Enum):
    OBSERVE = "observe"
    COMMAND = "command"


class LeaseError(RuntimeError):
    """Base error for session or command-lease rejections."""


class CommandLeaseUnavailableError(LeaseError):
    """Raised when another active session already holds or is transitioning command authority."""


class SessionExpiredError(LeaseError):
    """Raised when a session ID is unknown, expired, or closed."""


class CommandSequenceError(LeaseError):
    """Raised when command sequence numbers or timestamps violate monotonic order."""


class FailClosedLeaseError(LeaseError):
    """Raised when lease cleanup failed and further command ownership is blocked."""


class UncertainLeaseStateError(LeaseError):
    """Raised by an acquire callback when rollback failed and device ownership is uncertain."""


@dataclass(frozen=True, slots=True)
class LeaseGrant:
    """Receipt returned when opening an OBSERVE or COMMAND session."""

    session_id: str
    mode: SessionMode
    client_name: str
    lease_timeout_s: float
    command_timeout_s: float
    opened_monotonic_s: float


@dataclass(slots=True)
class _SessionRecord:
    session_id: str
    mode: SessionMode
    client_name: str
    last_seen_s: float
    last_command_s: float | None = None
    last_command_seq: int = 0
    last_command_timestamp_ns: int = 0


_SlotState = Literal["free", "acquiring", "held", "dispatching", "releasing"]


class SessionLeaseManager:
    """Thread-safe multi-observer, atomic single-command-owner lease coordinator."""

    def __init__(
        self,
        *,
        lease_timeout_s: float = 1.0,
        command_timeout_s: float = 0.75,
        monotonic: Callable[[], float] = time.monotonic,
        on_command_acquired: Callable[[str], None] | None = None,
        on_command_released: Callable[[str, str], None] | None = None,
    ) -> None:
        if not math.isfinite(lease_timeout_s) or lease_timeout_s <= 0:
            raise ValueError("lease_timeout_s must be finite and positive")
        if not math.isfinite(command_timeout_s) or command_timeout_s <= 0:
            raise ValueError("command_timeout_s must be finite and positive")
        self.lease_timeout_s = float(lease_timeout_s)
        self.command_timeout_s = float(command_timeout_s)
        self._monotonic = monotonic
        self._on_command_acquired = on_command_acquired
        self._on_command_released = on_command_released
        self._lock = threading.RLock()
        self._sessions: dict[str, _SessionRecord] = {}
        self._slot_state: _SlotState = "free"
        self._command_session_id: str | None = None
        self._pending_release: tuple[str, str] | None = None
        self._closed = False
        self._fatal_reason: str | None = None

    @property
    def command_session_id(self) -> str | None:
        self.expire_stale()
        with self._lock:
            return (
                self._command_session_id
                if self._slot_state in ("held", "dispatching")
                else None
            )

    @property
    def active_session_count(self) -> int:
        self.expire_stale()
        with self._lock:
            return len(self._sessions)

    @property
    def fatal_reason(self) -> str | None:
        with self._lock:
            return self._fatal_reason

    def _require_healthy_locked(self) -> None:
        if self._fatal_reason is not None:
            raise FailClosedLeaseError(self._fatal_reason)
        if self._closed:
            raise LeaseError("lease manager is closed")

    def _run_release_callback(self, session_id: str, reason: str) -> None:
        """Execute release callback OUTSIDE ``self._lock`` while slot remains ``releasing``."""
        if self._on_command_released is not None:
            try:
                self._on_command_released(session_id, reason)
            except BaseException as exc:
                with self._lock:
                    self._fatal_reason = (
                        f"command lease cleanup failed ({reason}) for session {session_id}: {exc}"
                    )
                if isinstance(exc, Exception):
                    raise FailClosedLeaseError(self._fatal_reason) from exc
                raise
        with self._lock:
            if self._command_session_id == session_id and self._slot_state == "releasing":
                self._command_session_id = None
                self._slot_state = "free"

    def _request_release_locked(self, session_id: str, reason: str) -> tuple[str, str] | None:
        """Transition command slot to ``releasing`` immediately, or defer if ``dispatching``."""
        if self._command_session_id != session_id:
            return None
        if self._slot_state == "held":
            self._slot_state = "releasing"
            return (session_id, reason)
        if self._slot_state == "dispatching":
            if self._pending_release is None:
                self._pending_release = (session_id, reason)
            return None
        return None

    def _collect_expired_locked(self) -> tuple[list[str], tuple[str, str] | None]:
        now = self._monotonic()
        expired_ids: list[str] = []
        command_to_release: tuple[str, str] | None = None

        for session_id, rec in list(self._sessions.items()):
            reason: str | None = None
            if now - rec.last_seen_s > self.lease_timeout_s:
                reason = "lease_timeout"
            elif (
                rec.mode is SessionMode.COMMAND
                and rec.last_command_s is not None
                and now - rec.last_command_s > self.command_timeout_s
            ):
                reason = "command_timeout"
            if reason is None:
                continue
            self._sessions.pop(session_id, None)
            expired_ids.append(session_id)
            if rec.mode is SessionMode.COMMAND:
                rel = self._request_release_locked(session_id, reason)
                if rel is not None:
                    command_to_release = rel
        return expired_ids, command_to_release

    def expire_stale(self) -> list[str]:
        """Expire any sessions that exceeded lease or command deadlines."""
        with self._lock:
            expired_ids, command_to_release = self._collect_expired_locked()
        if command_to_release is not None:
            self._run_release_callback(command_to_release[0], command_to_release[1])
        return expired_ids

    def open(self, *, mode: SessionMode, client_name: str) -> LeaseGrant:
        if not isinstance(mode, SessionMode):
            raise ValueError(f"mode must be a SessionMode enum, got {mode!r}")
        if not isinstance(client_name, str) or not client_name.strip():
            raise ValueError("client_name must be non-empty text")
        clean_name = client_name.strip()

        self.expire_stale()
        session_id = uuid.uuid4().hex
        if mode is SessionMode.OBSERVE:
            with self._lock:
                self._require_healthy_locked()
                now = self._monotonic()
                self._sessions[session_id] = _SessionRecord(
                    session_id=session_id,
                    mode=SessionMode.OBSERVE,
                    client_name=clean_name,
                    last_seen_s=now,
                )
                return LeaseGrant(
                    session_id=session_id,
                    mode=SessionMode.OBSERVE,
                    client_name=clean_name,
                    lease_timeout_s=self.lease_timeout_s,
                    command_timeout_s=self.command_timeout_s,
                    opened_monotonic_s=now,
                )

        with self._lock:
            self._require_healthy_locked()
            if self._slot_state != "free":
                raise CommandLeaseUnavailableError(
                    f"command lease unavailable (state={self._slot_state}, owner={self._command_session_id})"
                )
            self._slot_state = "acquiring"
            self._command_session_id = session_id

        if self._on_command_acquired is not None:
            try:
                self._on_command_acquired(session_id)
            except BaseException as exc:
                uncertain = isinstance(exc, UncertainLeaseStateError) or (
                    bool(_BASE_EXC_GROUP) and isinstance(exc, _BASE_EXC_GROUP)
                )
                with self._lock:
                    if uncertain:
                        self._fatal_reason = f"command acquisition cleanup failed: {exc}"
                    elif self._command_session_id == session_id and self._slot_state == "acquiring":
                        self._command_session_id = None
                        self._slot_state = "free"
                if uncertain and isinstance(exc, Exception):
                    raise FailClosedLeaseError(self._fatal_reason or str(exc)) from exc
                raise

        with self._lock:
            if self._closed or self._fatal_reason is not None:
                self._slot_state = "releasing"
                need_release = True
            else:
                need_release = False
                now = self._monotonic()
                self._sessions[session_id] = _SessionRecord(
                    session_id=session_id,
                    mode=SessionMode.COMMAND,
                    client_name=clean_name,
                    last_seen_s=now,
                    last_command_s=now,
                )
                self._slot_state = "held"
                grant = LeaseGrant(
                    session_id=session_id,
                    mode=SessionMode.COMMAND,
                    client_name=clean_name,
                    lease_timeout_s=self.lease_timeout_s,
                    command_timeout_s=self.command_timeout_s,
                    opened_monotonic_s=now,
                )
        if need_release:
            self._run_release_callback(session_id, "closed_during_open")
            raise LeaseError("lease manager closed during command open")
        return grant

    def _touch_session_locked(self, session_id: str) -> _SessionRecord:
        self._require_healthy_locked()
        rec = self._sessions.get(session_id)
        if rec is None:
            raise SessionExpiredError(f"session {session_id!r} is unknown or expired")
        rec.last_seen_s = self._monotonic()
        return rec

    def heartbeat(self, session_id: str) -> None:
        self.expire_stale()
        with self._lock:
            self._touch_session_locked(session_id)

    def require_observe(self, session_id: str) -> None:
        self.expire_stale()
        with self._lock:
            self._touch_session_locked(session_id)

    def execute_command(
        self,
        session_id: str,
        *,
        sequence: int,
        sent_monotonic_ns: int,
        dispatch: Callable[[], T],
        revoke_on_error: bool = True,
    ) -> T:
        """Atomically reserve command slot, validate seq/timestamp, dispatch, and commit.

        Because the slot transitions ``held -> dispatching`` before releasing ``self._lock``,
        no concurrent ``close_session()``, ``expire_stale()``, or ``open()`` can release or
        reassign actuator authority while ``dispatch()`` is executing.
        """
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence <= 0:
            raise CommandSequenceError("command sequence must be a positive integer")
        if (
            isinstance(sent_monotonic_ns, bool)
            or not isinstance(sent_monotonic_ns, int)
            or sent_monotonic_ns <= 0
        ):
            raise CommandSequenceError("sent_monotonic_ns must be a positive integer")

        self.expire_stale()
        with self._lock:
            rec = self._touch_session_locked(session_id)
            if (
                rec.mode is not SessionMode.COMMAND
                or self._command_session_id != session_id
                or self._slot_state != "held"
            ):
                raise CommandLeaseUnavailableError(
                    f"session {session_id!r} cannot dispatch command (state={self._slot_state})"
                )
            expected_seq = rec.last_command_seq + 1
            if sequence != expected_seq:
                raise CommandSequenceError(
                    f"expected contiguous command sequence {expected_seq}, got {sequence}"
                )
            if (
                rec.last_command_timestamp_ns > 0
                and sent_monotonic_ns <= rec.last_command_timestamp_ns
            ):
                raise CommandSequenceError(
                    f"command timestamp must strictly increase "
                    f"({sent_monotonic_ns} <= {rec.last_command_timestamp_ns})"
                )
            self._slot_state = "dispatching"
            self._pending_release = None

        deferred_release: tuple[str, str] | None = None
        try:
            result = dispatch()
        except BaseException:
            with self._lock:
                self._sessions.pop(session_id, None) if revoke_on_error else None
                pending = self._pending_release
                self._pending_release = None
                if revoke_on_error:
                    self._slot_state = "releasing"
                    deferred_release = pending or (session_id, "dispatch_error")
                elif pending is not None:
                    self._slot_state = "releasing"
                    deferred_release = pending
                else:
                    self._slot_state = "held"
            if deferred_release is not None:
                self._run_release_callback(deferred_release[0], deferred_release[1])
            raise

        with self._lock:
            pending = self._pending_release
            self._pending_release = None
            rec_after = self._sessions.get(session_id)
            if rec_after is not None and pending is None and not self._closed:
                rec_after.last_command_seq = sequence
                rec_after.last_command_timestamp_ns = sent_monotonic_ns
                now = self._monotonic()
                rec_after.last_seen_s = now
                rec_after.last_command_s = now
                self._slot_state = "held"
            else:
                self._sessions.pop(session_id, None)
                self._slot_state = "releasing"
                deferred_release = pending or (session_id, "closed_during_dispatch")

        if deferred_release is not None:
            self._run_release_callback(deferred_release[0], deferred_release[1])
        return result

    def close_session(self, session_id: str, *, reason: str = "closed") -> None:
        to_release: tuple[str, str] | None = None
        with self._lock:
            rec = self._sessions.pop(session_id, None)
            if rec is not None and rec.mode is SessionMode.COMMAND:
                to_release = self._request_release_locked(session_id, reason)
        if to_release is not None:
            self._run_release_callback(to_release[0], to_release[1])

    def shutdown(self) -> None:
        """Close all active sessions and release any command lease without reentrant deadlock."""
        to_release: tuple[str, str] | None = None
        with self._lock:
            self._closed = True
            self._sessions.clear()
            if self._command_session_id is not None:
                to_release = self._request_release_locked(self._command_session_id, "shutdown")
        if to_release is not None:
            self._run_release_callback(to_release[0], to_release[1])
