"""Shared raw-recording queue, file locks, and idle export worker.

Both OpenArm and Galaxea A1 use the same two-stage collection architecture:
1. Live teleoperation writes an immutable raw recording under
   ``<data_root>/recordings/<experiment>/<recording_id>/`` with an atomic
   ``episode.json`` manifest, allowing instant operator save without blocking
   on video encoding.
2. While idle, ``IdleExportWorker`` drains pending recordings into canonical
   LeRobot datasets and records outcomes under
   ``<data_root>/.bag-export-results/<recording_id>/result.json`` so the
   unified Web workspace displays live export progress via
   ``GET /api/collection/exports``.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import threading
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from typing import Any

from .artifacts import atomic_write_json

MANIFEST_NAME = "episode.json"
RECORDING_ID_RE = re.compile(r"^[0-9a-f]{32}$")
VALID_EXPORT_STATES = frozenset({"queued", "exported", "needs_review", "failed", "stationary"})
_DEFAULT_POLL_S = 3.0
_MAX_CRASH_RETRIES = 3


class CollectionExportBusy(RuntimeError):
    """Collection or another export already owns the processing lock."""


def sync_path(path: Path) -> None:
    """Fsync a file or directory descriptor."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def collection_export_lock(data_root: Path, *, wait_s: float = 0.0):
    """Acquire the process-wide lock serializing live collection and background export."""
    data_root = Path(data_root)
    data_root.mkdir(parents=True, exist_ok=True)
    with (data_root / ".collection-export.lock").open("a") as lock:
        deadline = monotonic() + wait_s
        while True:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if monotonic() >= deadline:
                    raise CollectionExportBusy(
                        "Collection or dataset export is already using the data pipeline."
                    ) from exc
                sleep(0.1)
        yield


@contextmanager
def lock_recording(data_root: Path, recording_id: str, *, exclusive: bool = False):
    """Acquire a shared or exclusive flock for one raw recording directory."""
    if not isinstance(recording_id, str) or RECORDING_ID_RE.fullmatch(recording_id) is None:
        raise ValueError("invalid raw recording identity")
    folder = Path(data_root) / ".bag-recording-locks"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{recording_id}.lock").open("a") as lock:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        fcntl.flock(lock.fileno(), mode | fcntl.LOCK_NB)
        yield


def recordings_root(data_root: Path) -> Path:
    return Path(data_root) / "recordings"


def export_result_path(data_root: Path, recording_id: str) -> Path:
    return Path(data_root) / ".bag-export-results" / recording_id / "result.json"


def export_request_path(data_root: Path, recording_id: str) -> Path:
    return export_result_path(data_root, recording_id).with_name("requested.json")


def write_queue_file(path: Path, record: dict[str, Any]) -> None:
    """Atomically write and fsync a queue request or result JSON file."""
    atomic_write_json(path, record)
    for entry in (path, path.parent, path.parent.parent, path.parent.parent.parent):
        if entry.exists():
            sync_path(entry)


def load_recording_manifest(recording: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads((recording / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if any(key not in payload for key in ("bag_id", "experiment", "status", "disposition")):
        return None
    if payload.get("experiment") != recording.parent.name:
        return None
    return payload


def raw_recordings(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Scan ``<root>/<experiment>/<recording_id>/episode.json`` safely."""
    root = Path(root)
    if not root.is_dir():
        return []
    found: list[tuple[Path, dict[str, Any]]] = []
    for experiment in sorted(root.iterdir()):
        if (
            experiment.name.startswith(".")
            or experiment.is_symlink()
            or not experiment.is_dir()
        ):
            continue
        for recording in sorted(experiment.iterdir()):
            if (
                recording.name.startswith(".")
                or recording.is_symlink()
                or not recording.is_dir()
            ):
                continue
            manifest = load_recording_manifest(recording)
            if manifest is not None:
                found.append((recording, manifest))
    return found


def automatic_recordings(data_root: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Return finalized, operator-saved recordings eligible for automatic export."""
    root = recordings_root(data_root)
    if not root.is_dir():
        return []
    return [
        (recording, manifest)
        for recording, manifest in raw_recordings(root)
        if (
            manifest.get("automatic_export") is True
            or export_request_path(data_root, recording.name).is_file()
        )
        and manifest.get("bag_id") == recording.name
        and manifest.get("status") == "finalized"
        and manifest.get("disposition") == "save"
        and type(manifest.get("end_ns")) is int
    ]


def pending_exports(data_root: Path) -> list[Path]:
    """Return oldest-first recordings awaiting a committed export result."""
    pending = [
        (manifest["end_ns"], recording)
        for recording, manifest in automatic_recordings(data_root)
        if not export_result_path(data_root, recording.name).is_file()
    ]
    return [recording for _, recording in sorted(pending)]


def enqueue_saved_recording(data_root: Path, recording: Path) -> None:
    """Mark one finalized, saved recording for background export (or retry if failed)."""
    root = recordings_root(data_root).resolve()
    recording = Path(recording).resolve(strict=True)
    if recording.parent.parent != root:
        raise ValueError(
            "queued recording must be inside the configured raw recordings directory"
        )
    manifest = json.loads((recording / MANIFEST_NAME).read_text(encoding="utf-8"))
    if (
        manifest.get("bag_id") != recording.name
        or manifest.get("experiment") != recording.parent.name
        or manifest.get("status") != "finalized"
        or manifest.get("disposition") != "save"
        or type(manifest.get("end_ns")) is not int
    ):
        raise ValueError("only finalized, operator-saved recordings with valid end_ns can be queued")
    result_path = export_result_path(data_root, recording.name)
    if result_path.is_file():
        try:
            existing = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = None
        if isinstance(existing, dict) and existing.get("state") == "failed":
            result_path.unlink(missing_ok=True)
        else:
            raise ValueError("this recording already has an export result")
    write_queue_file(
        export_request_path(data_root, recording.name),
        {"bag_id": recording.name},
    )


def export_overview(data_root: Path) -> dict[str, Any]:
    """Return ``{pending, latest}`` payload consumed by ``GET /api/collection/exports``."""
    return export_overview_multi((data_root,))


def export_overview_multi(data_roots: tuple[Path, ...] | list[Path]) -> dict[str, Any]:
    """Aggregate ``{pending, latest}`` across one or more data roots."""
    seen_roots: list[Path] = []
    for root in data_roots:
        resolved = Path(root).resolve()
        if resolved not in seen_roots:
            seen_roots.append(resolved)

    all_entries: list[tuple[Path, Path, dict[str, Any]]] = []
    for data_root in seen_roots:
        for recording, manifest in automatic_recordings(data_root):
            all_entries.append((data_root, recording, manifest))
    if not all_entries:
        return {"pending": 0, "latest": None}

    latest_root, recording, manifest = max(all_entries, key=lambda item: item[2]["end_ns"])
    result = export_result_path(latest_root, recording.name)
    latest: dict[str, Any] = {"task": manifest.get("task"), "state": "queued"}
    if result.is_file():
        try:
            saved = json.loads(result.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = None
        if isinstance(saved, dict):
            state = saved.get("state")
            if isinstance(state, str) and state in VALID_EXPORT_STATES:
                latest.update(
                    state=state,
                    detail=saved.get("detail"),
                    stored_frames=saved.get("stored_frames"),
                )
            else:
                latest.update(
                    state="failed",
                    detail=f"Invalid export result state: {state!r}",
                )
    return {
        "pending": sum(
            not export_result_path(root, path.name).is_file()
            for root, path, _ in all_entries
        ),
        "latest": latest,
    }


def _signal_process_group(proc: subprocess.Popen[bytes], sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.send_signal(sig)
        except ProcessLookupError:
            pass


class IdleExportWorker:
    """Run one background export subprocess at a time whenever the robot is idle."""

    def __init__(
        self,
        *,
        find_next_command: Callable[[], list[str] | None],
        cwd: Path,
        poll_s: float = _DEFAULT_POLL_S,
        on_warning: Callable[[str], None] | None = None,
    ) -> None:
        self._find_next_command = find_next_command
        self._cwd = Path(cwd)
        self._poll_s = float(poll_s)
        self._on_warning = on_warning
        self._lock = threading.Lock()
        self._closed = False
        self._process: subprocess.Popen[bytes] | None = None
        self._active_cmd: tuple[str, ...] | None = None
        self._interrupt_sent = False
        self._next_scan = 0.0
        self._crash_counts: dict[tuple[str, ...], int] = {}

    def tick(self, *, idle: bool) -> None:
        with self._lock:
            if self._closed:
                return
            if self._process is not None:
                rc = self._process.poll()
                if rc is None:
                    if not idle and not self._interrupt_sent:
                        self._interrupt_sent = True
                        _signal_process_group(self._process, signal.SIGINT)
                    return
                finished_cmd = self._active_cmd
                was_interrupted = self._interrupt_sent or rc in (-signal.SIGINT, 130)
                self._process = None
                self._active_cmd = None
                self._interrupt_sent = False
                if finished_cmd is not None:
                    if rc == 0 or was_interrupted:
                        self._crash_counts.pop(finished_cmd, None)
                    else:
                        count = self._crash_counts.get(finished_cmd, 0) + 1
                        self._crash_counts[finished_cmd] = count
                        backoff = min(60.0, self._poll_s * (2 ** min(count, 4)))
                        self._next_scan = monotonic() + backoff
                        if self._on_warning is not None:
                            self._on_warning(
                                f"Export job exited with code {rc} (attempt {count}/{_MAX_CRASH_RETRIES})"
                            )
            if not idle or monotonic() < self._next_scan:
                return
            self._next_scan = monotonic() + self._poll_s

        # Run command discovery outside the lock so close() is never blocked by slow I/O,
        # then re-check _closed atomically before spawning.
        try:
            cmd = self._find_next_command()
        except (OSError, ValueError) as exc:
            if self._on_warning is not None:
                self._on_warning(f"Could not scan pending exports: {exc}")
            return
        if not cmd:
            return
        cmd_key = tuple(cmd)

        with self._lock:
            if self._closed or self._process is not None:
                return
            if self._crash_counts.get(cmd_key, 0) >= _MAX_CRASH_RETRIES:
                return
            try:
                self._process = subprocess.Popen(
                    cmd,
                    cwd=self._cwd,
                    start_new_session=True,
                )
                self._active_cmd = cmd_key
                self._interrupt_sent = False
            except (OSError, ValueError) as exc:
                if self._on_warning is not None:
                    self._on_warning(f"Could not start a pending export: {exc}")

    def close(self) -> None:
        with self._lock:
            self._closed = True
            proc = self._process
            interrupt_sent = self._interrupt_sent
            self._interrupt_sent = True
        if proc is None or proc.poll() is not None:
            return
        if not interrupt_sent:
            _signal_process_group(proc, signal.SIGINT)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _signal_process_group(proc, signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                _signal_process_group(proc, signal.SIGKILL)
                proc.wait()


def run_export_job(
    *,
    data_root: Path,
    recording: Path,
    exporter: Callable[[Path, dict[str, Any]], dict[str, Any]],
    busy_exceptions: tuple[type[BaseException], ...] = (CollectionExportBusy,),
    error_handlers: Sequence[
        tuple[type[BaseException], Callable[[BaseException], dict[str, Any]]]
    ] = (),
    on_complete: Callable[[Path, dict[str, Any]], None] | None = None,
) -> dict[str, Any] | None:
    """Execute one queued raw-recording export and persist its structured result."""
    root = recordings_root(data_root).resolve()
    resolved = Path(recording).resolve(strict=True)
    pending_resolved = {item.resolve() for item in pending_exports(data_root)}
    if resolved.parent.parent != root or resolved not in pending_resolved:
        return None
    target = export_result_path(data_root, resolved.name)
    manifest = json.loads((resolved / MANIFEST_NAME).read_text(encoding="utf-8"))
    report: dict[str, Any] | None = None
    try:
        report = exporter(resolved, manifest)
    except busy_exceptions:
        return None
    except Exception as exc:
        for exc_type, handler in error_handlers:
            if isinstance(exc, exc_type):
                report = handler(exc)
                break
        if report is None:
            report = {"state": "failed", "detail": str(exc)}
    record = {
        "bag_id": manifest["bag_id"],
        "experiment": manifest["experiment"],
        **report,
    }
    write_queue_file(target, record)
    if on_complete is not None:
        on_complete(resolved, record)
    return record


def run_export_cli(
    *,
    description: str | None,
    load_config: Callable[[Path], Any],
    data_root_for: Callable[[Any], Path],
    run_job_fn: Callable[[Any, Path], Any],
    default_config: Path | None = None,
    nice_increment: int = 5,
    argv: Sequence[str] | None = None,
) -> int:
    """Shared CLI runner for ``--config`` / ``--job`` / ``--enqueue`` background export modules."""
    parser = argparse.ArgumentParser(description=description)
    if default_config is not None:
        parser.add_argument("--config", type=Path, default=default_config)
    else:
        parser.add_argument("--config", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--job", type=Path, help=argparse.SUPPRESS)
    mode.add_argument("--enqueue", type=Path, help="queue a previously saved recording")
    args = parser.parse_args(argv)
    config = load_config(args.config)
    data_root = data_root_for(config)
    if args.enqueue:
        enqueue_saved_recording(data_root, args.enqueue)
        return 0
    if nice_increment > 0:
        try:
            os.nice(nice_increment)
        except OSError:
            pass
    try:
        jobs = [args.job] if args.job else pending_exports(data_root)
        for item in jobs:
            run_job_fn(config, item)
    except KeyboardInterrupt:
        return 130
    return 0


__all__ = [
    "CollectionExportBusy",
    "IdleExportWorker",
    "MANIFEST_NAME",
    "RECORDING_ID_RE",
    "VALID_EXPORT_STATES",
    "automatic_recordings",
    "collection_export_lock",
    "enqueue_saved_recording",
    "export_overview",
    "export_overview_multi",
    "export_request_path",
    "export_result_path",
    "load_recording_manifest",
    "lock_recording",
    "pending_exports",
    "raw_recordings",
    "recordings_root",
    "run_export_cli",
    "run_export_job",
    "sync_path",
    "write_queue_file",
]
