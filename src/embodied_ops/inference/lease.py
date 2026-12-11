"""Ownership-safe inference endpoint leases with independent resource rollback."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass

from .contracts import InferenceEndpoint


@dataclass(frozen=True, slots=True)
class ManagedResource:
    """One independently managed resource (e.g. a remote worker or port tunnel).

    ``acquire`` performs an atomic check-or-start and returns ``(borrowed, release_fn)``.
    If ``borrowed`` is ``True``, the resource pre-existed and ``release_fn`` will not be
    called on lease exit.  If ``acquire`` raises partway, it is responsible for cleaning up
    any partial state it created before raising.
    """

    name: str
    acquire: Callable[[], tuple[bool, Callable[[], None]]]

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("resource name must be non-empty text")

    @classmethod
    def from_lifecycle(
        cls,
        name: str,
        *,
        is_alive: Callable[[], bool],
        start: Callable[[], None],
        stop: Callable[[], None],
    ) -> ManagedResource:
        """Convenience adapter for simple check/start/stop hooks."""

        def _acquire() -> tuple[bool, Callable[[], None]]:
            if is_alive():
                return True, (lambda: None)
            try:
                start()
            except BaseException:
                # Best-effort rollback of partial start when caller didn't roll back internally.
                if is_alive():
                    try:
                        stop()
                    except BaseException:
                        pass
                raise
            return False, stop

        return cls(name=name, acquire=_acquire)


class InferenceLeaseError(RuntimeError):
    """Raised when acquiring, verifying, or cleaning up an inference lease fails."""


class ManagedInferenceLease:
    """Context manager that owns ONLY the resources it acquired as non-borrowed.

    Invariants:
    - Re-entrant or concurrent ``__enter__`` is rejected immediately under lock.
    - Startup rollback handles ``BaseException`` (including ``KeyboardInterrupt``)
      and tears down only newly owned resources in reverse order.
    - If a cleanup fails on exit, its release handle is retained in ``failed_cleanups``
      rather than silently dropped, and if the ``with`` body already raised a primary
      exception, the primary exception is preserved instead of masked.
    """

    def __init__(
        self,
        endpoint: InferenceEndpoint,
        *,
        resources: Sequence[ManagedResource] = (),
        verify: Callable[[InferenceEndpoint], None] | None = None,
        on_cleanup_error: Callable[[list[tuple[str, Exception]]], None] | None = None,
    ) -> None:
        self.endpoint = endpoint
        self._resources = tuple(resources)
        self._verify = verify
        self._on_cleanup_error = on_cleanup_error
        self._lock = threading.Lock()
        self._state: str = "idle"  # idle | entering | active | exiting
        self._owned: list[tuple[str, Callable[[], None]]] = []
        self._borrowed: list[str] = []
        self._failed_cleanups: list[tuple[str, Callable[[], None], Exception]] = []

    @property
    def owned_resources(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(name for name, _ in self._owned)

    @property
    def borrowed_resources(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._borrowed)

    @property
    def failed_cleanups(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(name for name, _, _ in self._failed_cleanups)

    def _report_cleanup_errors(self, errors: list[tuple[str, Exception]]) -> None:
        if self._on_cleanup_error is not None and errors:
            try:
                self._on_cleanup_error(errors)
            except Exception:  # noqa: BLE001 - reporter must never mask primary exception
                pass

    def _release_owned(self) -> tuple[list[tuple[str, Exception]], BaseException | None]:
        with self._lock:
            to_stop = list(reversed(self._owned))
            self._owned.clear()
            self._borrowed.clear()

        errors: list[tuple[str, Exception]] = []
        retained: list[tuple[str, Callable[[], None], Exception]] = []
        fatal_interrupt: BaseException | None = None
        for name, release_fn in to_stop:
            try:
                release_fn()
            except Exception as exc:  # noqa: BLE001
                errors.append((name, exc))
                retained.append((name, release_fn, exc))
            except BaseException as exc:
                # Retain handle and keep stopping remaining owned resources before re-raising.
                err_wrap = RuntimeError(f"interrupted during cleanup: {type(exc).__name__}")
                errors.append((name, err_wrap))
                retained.append((name, release_fn, err_wrap))
                if fatal_interrupt is None:
                    fatal_interrupt = exc

        with self._lock:
            self._failed_cleanups.extend(retained)
            self._state = "idle"
        return errors, fatal_interrupt

    def retry_failed_cleanups(self) -> list[tuple[str, Exception]]:
        """Retry releasing any owned resources whose previous cleanup raised."""
        with self._lock:
            if self._state != "idle":
                raise InferenceLeaseError(f"cannot retry cleanups while lease is {self._state}")
            self._state = "retrying"
            pending = list(self._failed_cleanups)
            self._failed_cleanups.clear()

        errors: list[tuple[str, Exception]] = []
        still_failed: list[tuple[str, Callable[[], None], Exception]] = []
        fatal_interrupt: BaseException | None = None
        try:
            for name, release_fn, _prev in pending:
                try:
                    release_fn()
                except Exception as exc:  # noqa: BLE001
                    errors.append((name, exc))
                    still_failed.append((name, release_fn, exc))
                except BaseException as exc:
                    err_wrap = RuntimeError(f"interrupted during retry: {type(exc).__name__}")
                    errors.append((name, err_wrap))
                    still_failed.append((name, release_fn, err_wrap))
                    if fatal_interrupt is None:
                        fatal_interrupt = exc
        finally:
            with self._lock:
                self._failed_cleanups.extend(still_failed)
                self._state = "idle"
        if fatal_interrupt is not None:
            raise fatal_interrupt
        return errors

    def __enter__(self) -> InferenceEndpoint:
        with self._lock:
            if self._state != "idle":
                raise InferenceLeaseError(f"inference lease cannot be entered while {self._state}")
            if self._failed_cleanups:
                names = ", ".join(name for name, _, _ in self._failed_cleanups)
                raise InferenceLeaseError(
                    f"inference lease has unresolved failed cleanups ({names}); call retry_failed_cleanups()"
                )
            self._state = "entering"
            self._owned.clear()
            self._borrowed.clear()

        try:
            for res in self._resources:
                borrowed, release_fn = res.acquire()
                with self._lock:
                    if borrowed:
                        self._borrowed.append(res.name)
                    else:
                        self._owned.append((res.name, release_fn))
            if self._verify is not None:
                self._verify(self.endpoint)
        except BaseException as exc:
            cleanup_errors, fatal_int = self._release_owned()
            self._report_cleanup_errors(cleanup_errors)
            if fatal_int is not None and isinstance(exc, Exception):
                raise fatal_int from exc
            if cleanup_errors and isinstance(exc, Exception):
                detail = "; ".join(f"{name}: {err}" for name, err in cleanup_errors)
                raise InferenceLeaseError(
                    f"inference startup failed ({exc}); rollback errors: {detail}"
                ) from exc
            raise

        with self._lock:
            self._state = "active"
        return self.endpoint

    def __exit__(self, exc_type, exc, _tb) -> None:
        with self._lock:
            self._state = "exiting"
        errors, fatal_int = self._release_owned()
        self._report_cleanup_errors(errors)
        if fatal_int is not None and exc_type is None:
            raise fatal_int
        if errors and exc_type is None:
            detail = "; ".join(f"{name}: {err}" for name, err in errors)
            raise InferenceLeaseError(f"inference lease cleanup failed: {detail}")


class ExternalEndpointProvider:
    """Provider backed by already-running external inference endpoints."""

    def __init__(
        self,
        endpoints: Mapping[str, InferenceEndpoint],
        *,
        verify: Callable[[InferenceEndpoint], None] | None = None,
    ) -> None:
        self._endpoints = dict(endpoints)
        self._verify = verify

    def profiles(self) -> tuple[str, ...]:
        return tuple(sorted(self._endpoints))

    def acquire(self, profile_id: str) -> AbstractContextManager[InferenceEndpoint]:
        if profile_id not in self._endpoints:
            valid = ", ".join(sorted(self._endpoints))
            raise KeyError(f"unknown inference profile {profile_id!r}; expected one of: {valid}")
        endpoint = self._endpoints[profile_id]

        @contextmanager
        def _cm():
            if self._verify is not None:
                self._verify(endpoint)
            yield endpoint

        return _cm()
