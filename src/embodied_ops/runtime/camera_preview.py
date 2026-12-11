"""Shared background JPEG encoding & stream-state cache over ``CameraPreviewHttpServer``.

Pure Python standard library — keeps camera drivers, OpenCV JPEG encoding, and
ROI overlays inside robot runtimes while unifying thread lifecycle, startup
rollback, FPS/freshness accounting, and HTTP notification plumbing.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any

from .camera import CameraFrame
from .camera_http import CameraPreviewHttpServer

ExtraGetHandler = Callable[
    [str, dict[str, list[str]]],
    tuple[int, str, bytes, dict[str, str]] | None,
]


@dataclass
class PreviewStreamState:
    """Thread-protected cached preview state for one camera stream."""

    last_source_seq: int = -1
    encoded_source_seq: int = -1
    source_monotonic_s: float | None = None
    jpeg: bytes | None = None
    encoded_seq: int = -1
    encode_times: deque[float] = field(default_factory=lambda: deque(maxlen=30))
    error: str | None = None


@dataclass(frozen=True)
class PreviewFrameUpdate:
    """Successful encoded JPEG frame update for one stream."""

    role: str
    source_seq: int
    source_monotonic_s: float
    jpeg: bytes


@dataclass(frozen=True)
class PreviewErrorUpdate:
    """Per-stream capture or encoding error update."""

    role: str
    error: str
    source_seq: int | None = None


PreviewUpdate = PreviewFrameUpdate | PreviewErrorUpdate


class ThreadedCameraPreviewServer:
    """Manage a background JPEG encoding loop feeding ``CameraPreviewHttpServer``.

    Implements ``embodied_ops.runtime.CameraReader`` so callers can serve
    ``/healthz``, ``/{role}.mjpg``, and ``/snapshot/{role}.jpg`` without
    duplicating thread/HTTP lifecycle or stream freshness bookkeeping.
    """

    def __init__(
        self,
        *,
        roles: Sequence[str] = (),
        host: str,
        port: int,
        fps: float,
        max_age_s: float,
        poll_streams: Callable[[dict[str, int]], Sequence[PreviewUpdate]],
        role_aliases: Mapping[str, str] | None = None,
        unknown_snapshot_status: int = int(HTTPStatus.SERVICE_UNAVAILABLE),
        server_version: str = "EmbodiedOpsCameraPreview/1",
        thread_name: str = "camera-preview-encoder",
        extra_get_handler: ExtraGetHandler | None = None,
        extra_stream_health: Callable[[str, PreviewStreamState], Mapping[str, Any]] | None = None,
        post_health: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if fps <= 0:
            raise ValueError("fps must be positive")
        if max_age_s <= 0:
            raise ValueError("max_age_s must be positive")
        self._host = host
        self._port = int(port)
        self._fps = float(fps)
        self._max_age_s = float(max_age_s)
        self._poll_streams = poll_streams
        self._role_aliases = dict(role_aliases or {})
        self._unknown_snapshot_status = int(unknown_snapshot_status)
        self._server_version = server_version
        self._thread_name = thread_name
        self._extra_get_handler = extra_get_handler
        self._extra_stream_health = extra_stream_health
        self._post_health = post_health
        self._monotonic = monotonic
        self._streams: dict[str, PreviewStreamState] = {
            role: PreviewStreamState() for role in roles
        }
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._stop = threading.Event()
        self._http: CameraPreviewHttpServer | None = None
        self._encoder_thread: threading.Thread | None = None

    def __enter__(self) -> ThreadedCameraPreviewServer:
        self.start()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    @property
    def running(self) -> bool:
        return self._http is not None

    @property
    def bound_port(self) -> int:
        http_server = self._http
        if http_server is None:
            raise RuntimeError("camera preview is not running")
        return http_server.bound_port

    def register_role(self, role: str) -> None:
        with self._lifecycle_lock:
            if self._http is not None:
                raise RuntimeError("cannot register camera streams after preview starts")
            with self._lock:
                self._streams[role] = PreviewStreamState()

    def camera_roles(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._streams.keys())

    def latest_jpeg(self, role: str) -> CameraFrame | None:
        resolved = self._role_aliases.get(role, role)
        with self._lock:
            state = self._streams.get(resolved)
            if (
                state is None
                or state.jpeg is None
                or state.source_monotonic_s is None
            ):
                return None
            return CameraFrame(
                role=role,
                jpeg_bytes=state.jpeg,
                seq=max(0, state.encoded_source_seq),
                monotonic_s=state.source_monotonic_s,
            )

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._http is not None:
                raise RuntimeError("camera preview is already running")
            if self._encoder_thread is not None and self._encoder_thread.is_alive():
                raise RuntimeError("previous camera preview encoder thread is still running")
            self._stop.clear()
            http_server = CameraPreviewHttpServer(
                self,
                host=self._host,
                port=self._port,
                max_age_s=self._max_age_s,
                mjpeg_fps=self._fps,
                role_aliases=self._role_aliases,
                unknown_snapshot_status=self._unknown_snapshot_status,
                server_version=self._server_version,
                health_provider=self.health,
                extra_get_handler=self._extra_get_handler,
                monotonic=self._monotonic,
            )
            encoder_thread = threading.Thread(
                target=self._encode_loop,
                name=self._thread_name,
                daemon=True,
            )
            try:
                http_server.start()
                encoder_thread.start()
            except BaseException:
                self._stop.set()
                try:
                    http_server.close(timeout_s=2.0)
                finally:
                    if encoder_thread.ident is not None:
                        encoder_thread.join(timeout=2.0)
                    self._http = None
                    self._encoder_thread = (
                        encoder_thread if encoder_thread.is_alive() else None
                    )
                raise
            self._http = http_server
            self._encoder_thread = encoder_thread

    def close(self) -> None:
        with self._lifecycle_lock:
            http_server = self._http
            encoder_thread = self._encoder_thread
            if http_server is None and (
                encoder_thread is None or not encoder_thread.is_alive()
            ):
                return
            self._stop.set()
            http_err: BaseException | None = None
            try:
                if http_server is not None:
                    http_server.close(timeout_s=2.0)
            except BaseException as exc:
                http_err = exc
            finally:
                if encoder_thread is not None and encoder_thread.ident is not None:
                    encoder_thread.join(timeout=2.0)
                enc_alive = encoder_thread is not None and encoder_thread.is_alive()
                if http_err is None:
                    self._http = None
                if not enc_alive:
                    self._encoder_thread = None
            if http_err is not None:
                raise http_err
            if enc_alive and encoder_thread is not None:
                raise RuntimeError(
                    f"camera preview threads did not stop: {[encoder_thread.name]}"
                )

    def health(self) -> dict[str, Any]:
        streams: dict[str, Any] = {}
        with self._lock:
            now = self._monotonic()
            for role, state in self._streams.items():
                age_s = (
                    None
                    if state.source_monotonic_s is None
                    else max(0.0, now - state.source_monotonic_s)
                )
                times = tuple(state.encode_times)
                preview_fps = 0.0
                if len(times) >= 2 and times[-1] > times[0]:
                    preview_fps = (len(times) - 1) / (times[-1] - times[0])
                entry: dict[str, Any] = {
                    "ready": state.jpeg is not None,
                    "fresh": age_s is not None and age_s <= self._max_age_s,
                    "preview_fps": round(preview_fps, 2),
                    "age_s": None if age_s is None else round(age_s, 3),
                    "error": state.error,
                }
                if self._extra_stream_health is not None:
                    entry.update(self._extra_stream_health(role, state))
                streams[role] = entry
        ok = all(
            item["ready"] and item["fresh"] and item["error"] is None
            for item in streams.values()
        )
        payload: dict[str, Any] = {"ok": ok, "streams": streams}
        if self._post_health is not None:
            payload = self._post_health(payload)
        return payload

    def _encode_loop(self) -> None:
        interval_s = 1.0 / self._fps
        while not self._stop.is_set():
            started = self._monotonic()
            updated = False
            with self._lock:
                last_seqs = {
                    role: state.last_source_seq for role, state in self._streams.items()
                }
            try:
                updates = self._poll_streams(last_seqs)
            except Exception as exc:
                message = f"{type(exc).__name__}: {exc}"
                with self._lock:
                    for state in self._streams.values():
                        state.error = message
                updated = True
            else:
                if updates:
                    now = self._monotonic()
                    with self._lock:
                        for item in updates:
                            state = self._streams.get(item.role)
                            if state is None:
                                continue
                            if isinstance(item, PreviewFrameUpdate):
                                state.last_source_seq = item.source_seq
                                state.encoded_source_seq = item.source_seq
                                state.source_monotonic_s = item.source_monotonic_s
                                state.jpeg = item.jpeg
                                state.encoded_seq += 1
                                state.encode_times.append(now)
                                state.error = None
                                updated = True
                            elif isinstance(item, PreviewErrorUpdate):
                                if item.source_seq is not None:
                                    state.last_source_seq = item.source_seq
                                state.error = item.error
                                updated = True
            http_server = self._http
            if updated and http_server is not None:
                http_server.notify_frame()
            remaining = interval_s - (self._monotonic() - started)
            self._stop.wait(max(0.001, remaining))


__all__ = [
    "PreviewErrorUpdate",
    "PreviewFrameUpdate",
    "PreviewStreamState",
    "PreviewUpdate",
    "ThreadedCameraPreviewServer",
]
