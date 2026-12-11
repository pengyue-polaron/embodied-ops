"""Shared atomic LeRobot v3 episode append transaction primitives.

Pure Python standard library — knows nothing about robot joint schemas,
provenance formats, or LeRobot runtime imports. Robot runtimes supply backend
creation/resumption, provenance/sidecar writers, and staged-tree validation.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

from embodied_ops.artifacts import OutputDirectoryTransaction


class EpisodeDatasetBackend(Protocol):
    """Minimal LeRobotDataset surface needed for one atomic episode append."""

    def add_frame(self, frame: dict[str, Any]) -> None: ...

    def save_episode(self, parallel_encoding: bool = False) -> None: ...

    def clear_episode_buffer(self) -> None: ...

    def finalize(self) -> None: ...


def validate_no_transaction_leftovers(target_root: Path) -> None:
    """Reject reuse beside an unfinished hidden staging or backup directory."""

    parent = target_root.parent
    if not parent.is_dir():
        return
    prefixes = (
        f".{target_root.name}.staging-",
        f".{target_root.name}.backup-",
    )
    leftovers = sorted(
        path.name for path in parent.iterdir() if path.name.startswith(prefixes)
    )
    if leftovers:
        raise ValueError(
            f"dataset has an unfinished transaction; inspect it before reuse: {leftovers}"
        )


def validate_real_dataset_tree(root: Path) -> None:
    """Ensure a dataset directory contains only regular files and real directories."""

    for directory, names, files in os.walk(root, followlinks=False):
        directory_path = Path(directory)
        for name in (*names, *files):
            path = directory_path / name
            mode = os.lstat(path).st_mode
            if stat.S_ISLNK(mode):
                raise ValueError(f"canonical dataset refuses symbolic links: {path}")
            if not stat.S_ISDIR(mode) and not stat.S_ISREG(mode):
                raise ValueError(f"canonical dataset refuses special files: {path}")


def copy_dataset_snapshot(
    source: Path,
    target: Path,
    *,
    hardlink_roots: tuple[str, ...] = ("data", "videos", "images"),
    require_hardlinks: bool = True,
) -> None:
    """Copy metadata and hard-link immutable data/video payloads into a staging snapshot."""

    hardlink_set = set(hardlink_roots)
    target.mkdir(parents=True)
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        destination = target / relative
        mode = os.lstat(path).st_mode
        if stat.S_ISLNK(mode):
            raise ValueError(f"dataset snapshot refuses symbolic links: {path}")
        if stat.S_ISDIR(mode):
            destination.mkdir(parents=True, exist_ok=True)
            continue
        if not stat.S_ISREG(mode):
            raise ValueError(f"dataset snapshot refuses special files: {path}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if relative.parts[0] in hardlink_set:
            try:
                os.link(path, destination)
            except OSError as exc:
                if require_hardlinks:
                    raise RuntimeError(
                        f"atomic append requires hard-link support for payload {path}"
                    ) from exc
                shutil.copy2(path, destination)
        else:
            shutil.copy2(path, destination)


def read_json_object(path: Path, *, label: str = "JSON object") -> dict[str, Any]:
    """Read and validate a UTF-8 JSON object file."""

    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {label} {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object for {label}: {path}")
    return value


def non_negative_json_int(value: Mapping[str, Any], key: str) -> int:
    """Return a validated non-negative integer field (rejecting booleans)."""

    result = value.get(key)
    if isinstance(result, bool) or not isinstance(result, int) or result < 0:
        raise ValueError(f"{key} must be a non-negative integer")
    return result


class AtomicLeRobotEpisode:
    """Append one episode via a hidden sibling snapshot and atomic directory swap.

    Handles pre-flight inspection, hidden staging creation, hard-linked payload
    snapshotting, backend create/resume, save + finalize, staged validation,
    atomic commit, and cleanup preserving primary exceptions.
    """

    def __init__(
        self,
        *,
        target_root: Path,
        prepare_existing: Callable[[], int],
        create_backend: Callable[[Path], EpisodeDatasetBackend],
        resume_backend: Callable[[Path], EpisodeDatasetBackend],
        on_before_commit: Callable[[Path, dict[str, Any]], None],
        validate_staged: Callable[[Path], Any],
        parallel_encoding: bool = False,
        hardlink_roots: tuple[str, ...] = ("data", "videos", "images"),
    ) -> None:
        self._target_root = target_root
        self._prepare_existing = prepare_existing
        self._create_backend = create_backend
        self._resume_backend = resume_backend
        self._on_before_commit = on_before_commit
        self._validate_staged = validate_staged
        self._parallel_encoding = bool(parallel_encoding)
        self._hardlink_roots = hardlink_roots
        self._transaction: OutputDirectoryTransaction | None = None
        self._dataset: EpisodeDatasetBackend | None = None
        self._episode_index = 0
        self._finalized = False
        self._committed = False

    @property
    def episode_index(self) -> int:
        return self._episode_index

    @property
    def active(self) -> bool:
        return self._dataset is not None and not self._committed

    @property
    def committed(self) -> bool:
        return self._committed

    def __enter__(self) -> AtomicLeRobotEpisode:
        existing_episodes = int(self._prepare_existing())
        if existing_episodes < 0:
            raise ValueError("existing episode count must be non-negative")
        self._episode_index = existing_episodes
        exists = existing_episodes > 0
        transaction = OutputDirectoryTransaction(
            self._target_root,
            overwrite=exists,
            precreate_staging=False,
        )
        transaction.__enter__()
        self._transaction = transaction
        assert transaction.path is not None
        try:
            if exists:
                copy_dataset_snapshot(
                    self._target_root,
                    transaction.path,
                    hardlink_roots=self._hardlink_roots,
                    require_hardlinks=True,
                )
                self._dataset = self._resume_backend(transaction.path)
            else:
                self._dataset = self._create_backend(transaction.path)
        except BaseException as error:
            try:
                transaction.__exit__(type(error), error, error.__traceback__)
            except BaseException:
                pass
            self._transaction = None
            self._dataset = None
            raise
        return self

    def add_frame(self, frame: dict[str, Any]) -> None:
        if self._dataset is None:
            raise RuntimeError("episode transaction has not started")
        self._dataset.add_frame(frame)

    def commit(self) -> Path:
        if self._dataset is None or self._transaction is None:
            raise RuntimeError("episode transaction has not started")
        if self._committed:
            raise RuntimeError("episode transaction was already committed")
        self._dataset.save_episode(parallel_encoding=self._parallel_encoding)
        self._finalize()
        assert self._transaction.path is not None
        info = read_json_object(
            self._transaction.path / "meta/info.json", label="staged LeRobot info"
        )
        self._on_before_commit(self._transaction.path, info)
        self._validate_staged(self._transaction.path)
        try:
            return self._transaction.commit()
        finally:
            # Publication precedes displaced-backup cleanup. Preserve committed state
            # even if cleanup raises PublishedOutputCleanupError.
            self._committed = self._transaction.committed

    def discard(self) -> None:
        if self._dataset is not None:
            self._dataset.clear_episode_buffer()

    def _finalize(self) -> None:
        if self._dataset is not None and not self._finalized:
            self._dataset.finalize()
            self._finalized = True

    def __exit__(self, exc_type, exc, traceback) -> None:
        cleanup_error: BaseException | None = None
        try:
            if not self._committed:
                try:
                    self.discard()
                except BaseException as error:
                    cleanup_error = error
                finally:
                    try:
                        self._finalize()
                    except BaseException as error:
                        if cleanup_error is None:
                            cleanup_error = error
        finally:
            tx = self._transaction
            self._transaction = None
            self._dataset = None
            if tx is not None:
                try:
                    tx.__exit__(exc_type, exc, traceback)
                except BaseException as error:
                    if exc_type is None and cleanup_error is None:
                        cleanup_error = error
        if exc_type is None and cleanup_error is not None:
            raise cleanup_error


__all__ = [
    "AtomicLeRobotEpisode",
    "EpisodeDatasetBackend",
    "copy_dataset_snapshot",
    "non_negative_json_int",
    "read_json_object",
    "validate_no_transaction_leftovers",
    "validate_real_dataset_tree",
]
