"""Hardware-independent camera frame contracts and stdlib HTTP preview server."""

from __future__ import annotations

import http.client
import json
import math
import select
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol, runtime_checkable
from urllib.parse import parse_qs, quote, unquote, urlsplit

from ..collection import require_fresh_sample

DEFAULT_PREVIEW_SOCKET_TIMEOUT_S = 15.0
DEFAULT_HTTP_CAMERA_MAX_BYTES = 8 * 1024 * 1024
_RESERVED_RESPONSE_HEADERS = frozenset({"content-type", "content-length", "cache-control"})


def _is_valid_role_segment(role: str) -> bool:
    if not isinstance(role, str) or not role:
        return False
    if role in (".", "..") or "/" in role or "\\" in role or any(ch.isspace() for ch in role):
        return False
    return True


def _validate_http_base_url(base_url: str) -> str:
    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError("base_url must be a non-empty HTTP URL")
    cleaned = base_url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"base_url must be a valid http(s) URL, got {base_url!r}")
    if parsed.query or parsed.fragment or ";" in parsed.path:
        raise ValueError(f"base_url must not contain query, fragment, or params: {base_url!r}")
    return cleaned


def _peer_disconnected(sock: socket.socket) -> bool:
    """Non-destructively detect whether the remote HTTP client has closed the socket."""
    try:
        readable, _, errored = select.select([sock], [], [sock], 0.0)
        if errored:
            return True
        if readable:
            peeked = sock.recv(1, socket.MSG_PEEK)
            return len(peeked) == 0
        return False
    except OSError:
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


class _TrackedPreviewHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        owner: CameraPreviewHttpServer,
    ) -> None:
        self._owner = owner
        super().__init__(server_address, handler_cls)

    def process_request(self, request: Any, client_address: Any) -> None:
        with self._owner._workers_lock:
            self._owner._active_workers += 1
            if isinstance(request, socket.socket):
                self._owner._active_sockets.add(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            with self._owner._workers_lock:
                if isinstance(request, socket.socket):
                    self._owner._active_sockets.discard(request)
                self._owner._active_workers -= 1
                if self._owner._active_workers == 0:
                    self._owner._workers_cv.notify_all()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._owner._workers_lock:
                if isinstance(request, socket.socket):
                    self._owner._active_sockets.discard(request)
                self._owner._active_workers -= 1
                if self._owner._active_workers == 0:
                    self._owner._workers_cv.notify_all()


class CameraPreviewHttpServer:
    """Zero-dependency stdlib HTTP server for MJPEG, JPEG snapshots, and camera health.

    Consumes any :class:`CameraReader` without owning hardware capture devices or
    requiring OpenCV/NumPy. Serves:

    - ``GET /healthz`` (and ``/health``): ``200`` when healthy, ``503`` otherwise.
    - ``GET /snapshot/{role}.jpg``: latest cached JPEG with ``X-Frame-Seq`` and
      ``X-Frame-Age-Ms`` headers (rejects invalid future-dated frames with ``503``).
    - ``GET /{role}.mjpg``: throttled ``multipart/x-mixed-replace`` MJPEG stream.
    - Optional ``GET /`` dashboard HTML and ``extra_get_handler`` hook.
    """

    def __init__(
        self,
        reader: CameraReader,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        max_age_s: float = 0.5,
        mjpeg_fps: float = 10.0,
        role_aliases: Mapping[str, str] | None = None,
        unknown_snapshot_status: int = int(HTTPStatus.NOT_FOUND),
        server_version: str = "EmbodiedCameraPreview/1",
        index_html: str | Callable[[], str] | None = None,
        health_provider: Callable[[], dict[str, Any]] | None = None,
        error_provider: Callable[[str], str | None] | None = None,
        extra_get_handler: Callable[
            [str, dict[str, list[str]]],
            tuple[int, str, bytes] | tuple[int, str, bytes, Mapping[str, str]] | None,
        ]
        | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        socket_timeout_s: float = DEFAULT_PREVIEW_SOCKET_TIMEOUT_S,
    ) -> None:
        if max_age_s <= 0 or not math.isfinite(max_age_s):
            raise ValueError("max_age_s must be positive and finite")
        if mjpeg_fps <= 0 or not math.isfinite(mjpeg_fps):
            raise ValueError("mjpeg_fps must be positive and finite")
        if socket_timeout_s <= 0 or not math.isfinite(socket_timeout_s):
            raise ValueError("socket_timeout_s must be positive and finite")
        self.reader = reader
        self.host = host
        self.port = int(port)
        self.max_age_s = float(max_age_s)
        self.mjpeg_fps = float(mjpeg_fps)
        self._role_aliases = dict(role_aliases or {})
        self._unknown_snapshot_status = int(unknown_snapshot_status)
        self._server_version = server_version
        self._index_html = index_html
        self._health_provider = health_provider
        self._error_provider = error_provider
        self._extra_get_handler = extra_get_handler
        self._monotonic = monotonic
        self.socket_timeout_s = float(socket_timeout_s)

        self._lifecycle_lock = threading.Lock()
        self._condition = threading.Condition()
        self._run_stop: threading.Event | None = None
        self._httpd: ThreadingHTTPServer | None = None
        self._server_thread: threading.Thread | None = None
        self._closing = False
        self._workers_lock = threading.Lock()
        self._workers_cv = threading.Condition(self._workers_lock)
        self._active_workers: int = 0
        self._active_sockets: set[socket.socket] = set()

    def __enter__(self) -> CameraPreviewHttpServer:
        self.start()
        return self

    def __exit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        self.close()

    @property
    def bound_port(self) -> int:
        with self._lifecycle_lock:
            if self._httpd is None:
                raise RuntimeError("camera preview HTTP server is not running")
            return int(self._httpd.server_address[1])

    @property
    def url(self) -> str:
        with self._lifecycle_lock:
            if self._httpd is None:
                return f"http://{self.host}:{self.port}"
            host, port = self._httpd.server_address
            return f"http://{host}:{port}"

    def notify_frame(self) -> None:
        """Wake waiting MJPEG clients immediately when a new frame is cached."""
        with self._condition:
            self._condition.notify_all()

    def _resolve_role(self, raw_role: str) -> str:
        return self._role_aliases.get(raw_role, raw_role)

    def _known_roles(self) -> tuple[str, ...]:
        return tuple(self.reader.camera_roles())

    def health(self) -> dict[str, Any]:
        if self._health_provider is not None:
            return self._health_provider()
        streams: dict[str, dict[str, Any]] = {}
        roles = self._known_roles()
        for role in roles:
            frame = self.reader.latest_jpeg(role)
            now = float(self._monotonic())
            err = self._error_provider(role) if self._error_provider is not None else None
            if frame is None:
                streams[role] = {
                    "ready": False,
                    "fresh": False,
                    "age_s": None,
                    "seq": None,
                    "error": err,
                }
            else:
                age_s = now - float(frame.monotonic_s)
                fresh = 0.0 <= age_s <= self.max_age_s
                streams[role] = {
                    "ready": True,
                    "fresh": fresh,
                    "age_s": round(age_s, 4),
                    "seq": frame.seq,
                    "error": err,
                }
        ok = bool(streams) and all(
            s["ready"] and s["fresh"] and s["error"] is None for s in streams.values()
        )
        return {"ok": ok, "streams": streams}

    def start(self) -> str:
        """Start the HTTP server in a daemon thread and return its base URL."""
        with self._lifecycle_lock:
            if self._closing:
                raise RuntimeError("camera preview HTTP server is closing")
            if self._httpd is not None:
                raise RuntimeError("camera preview HTTP server is already running")
            if self._server_thread is not None and self._server_thread.is_alive():
                raise RuntimeError("previous camera preview HTTP thread is still shutting down")
            with self._workers_lock:
                if self._active_workers > 0:
                    raise RuntimeError(
                        f"previous camera preview still has {self._active_workers} active workers"
                    )
            run_stop = threading.Event()
            self._run_stop = run_stop
            httpd = _TrackedPreviewHTTPServer(
                (self.host, self.port), self._build_handler(run_stop), self
            )
            self._httpd = httpd
            thread = threading.Thread(
                target=httpd.serve_forever,
                kwargs={"poll_interval": 0.1},
                name="embodied-camera-preview-http",
                daemon=True,
            )
            self._server_thread = thread
            try:
                thread.start()
            except BaseException:
                run_stop.set()
                httpd.server_close()
                self._httpd = None
                self._server_thread = None
                self._run_stop = None
                raise
            host, port = httpd.server_address
            return f"http://{host}:{port}"

    def _shutdown_active_sockets(self) -> None:
        with self._workers_lock:
            active_socks = list(self._active_sockets)
        for sock in active_socks:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def close(self, *, timeout_s: float = 2.0) -> None:
        """Stop accepting requests, abort active sockets/MJPEG streams, and drain workers."""
        deadline = time.monotonic() + max(0.1, float(timeout_s))
        with self._lifecycle_lock:
            httpd = self._httpd
            thread = self._server_thread
            run_stop = self._run_stop
            with self._workers_lock:
                has_workers = self._active_workers > 0
            if httpd is None and (thread is None or not thread.is_alive()) and not has_workers:
                return
            self._closing = True
            if run_stop is not None:
                run_stop.set()
            with self._condition:
                self._condition.notify_all()
            try:
                # Stop accepting new sockets first so no newly accepted socket escapes drain.
                if httpd is not None:
                    if thread is not None and thread.is_alive():
                        httpd.shutdown()
                    httpd.server_close()
                if thread is not None and thread is not threading.current_thread():
                    thread.join(timeout=max(0.05, deadline - time.monotonic()))
                # Abort every registered client socket (including idle/blocked MJPEG streams).
                self._shutdown_active_sockets()
                with self._condition:
                    self._condition.notify_all()
                with self._workers_lock:
                    workers_idle = self._workers_cv.wait_for(
                        lambda: self._active_workers == 0,
                        timeout=max(0.05, deadline - time.monotonic()),
                    )
                still_running = (thread is not None and thread.is_alive()) or not workers_idle
                if still_running:
                    raise RuntimeError("camera preview HTTP server did not stop within timeout")
            finally:
                if self._httpd is httpd:
                    self._httpd = None
                    if thread is None or not thread.is_alive():
                        self._server_thread = None
                    self._run_stop = None
                self._closing = False

    def _build_handler(self, run_stop: threading.Event) -> type[BaseHTTPRequestHandler]:
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            server_version = outer._server_version
            timeout = outer.socket_timeout_s

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_bytes(
                self,
                status: int,
                content_type: str,
                body: bytes,
                *,
                extra_headers: Mapping[str, str] | None = None,
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                if extra_headers:
                    for key, value in extra_headers.items():
                        if key.lower() not in _RESERVED_RESPONSE_HEADERS:
                            self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                parsed = urlsplit(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)

                if path == "/" and outer._index_html is not None:
                    html = outer._index_html() if callable(outer._index_html) else outer._index_html
                    self._send_bytes(
                        int(HTTPStatus.OK),
                        "text/html; charset=utf-8",
                        html.encode("utf-8"),
                    )
                    return

                if path in ("/healthz", "/health"):
                    try:
                        payload = outer.health()
                        if not isinstance(payload, dict):
                            raise TypeError("health payload must be a dict")
                        body = json.dumps(payload, allow_nan=False).encode("utf-8")
                        status = (
                            int(HTTPStatus.OK)
                            if bool(payload.get("ok"))
                            else int(HTTPStatus.SERVICE_UNAVAILABLE)
                        )
                    except Exception as exc:  # noqa: BLE001
                        fallback = {
                            "ok": False,
                            "reason": "HEALTH_ERROR",
                            "detail": f"{type(exc).__name__}: {exc}",
                        }
                        body = json.dumps(fallback, allow_nan=False).encode("utf-8")
                        status = int(HTTPStatus.SERVICE_UNAVAILABLE)
                    self._send_bytes(status, "application/json; charset=utf-8", body)
                    return

                if path.startswith("/snapshot/") and path.endswith(".jpg") and path.count("/") == 2:
                    raw_role = unquote(path[len("/snapshot/") : -len(".jpg")])
                    self._handle_snapshot(raw_role)
                    return

                if path.startswith("/") and path.endswith(".mjpg") and path.count("/") == 1:
                    raw_role = unquote(path[1 : -len(".mjpg")])
                    self._handle_mjpeg(raw_role)
                    return

                if outer._extra_get_handler is not None:
                    custom = outer._extra_get_handler(path, query)
                    if custom is not None:
                        if len(custom) == 4:
                            status, content_type, data, hdrs = custom
                            self._send_bytes(status, content_type, data, extra_headers=hdrs)
                        else:
                            status, content_type, data = custom
                            self._send_bytes(status, content_type, data)
                        return

                self.send_error(HTTPStatus.NOT_FOUND)

            def _handle_snapshot(self, raw_role: str) -> None:
                if not _is_valid_role_segment(raw_role):
                    self.send_error(outer._unknown_snapshot_status)
                    return
                role = outer._resolve_role(raw_role)
                if role not in outer._known_roles():
                    self.send_error(outer._unknown_snapshot_status)
                    return
                frame = outer.reader.latest_jpeg(role)
                if frame is None:
                    self.send_error(HTTPStatus.SERVICE_UNAVAILABLE)
                    return
                age_s = float(outer._monotonic()) - float(frame.monotonic_s)
                if not math.isfinite(age_s) or age_s < 0.0:
                    self.send_error(HTTPStatus.SERVICE_UNAVAILABLE, "invalid frame timestamp")
                    return
                headers = {
                    "X-Frame-Seq": str(frame.seq),
                    "X-Frame-Age-Ms": f"{age_s * 1000.0:.2f}",
                }
                self._send_bytes(
                    int(HTTPStatus.OK),
                    "image/jpeg",
                    frame.jpeg_bytes,
                    extra_headers=headers,
                )

            def _handle_mjpeg(self, raw_role: str) -> None:
                if not _is_valid_role_segment(raw_role):
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                role = outer._resolve_role(raw_role)
                if role not in outer._known_roles():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                interval_s = 1.0 / outer.mjpeg_fps
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                self.end_headers()
                last_seq = -1
                try:
                    while not run_stop.is_set():
                        if _peer_disconnected(self.connection):
                            return
                        frame = outer.reader.latest_jpeg(role)
                        if frame is None or frame.seq == last_seq:
                            with outer._condition:
                                outer._condition.wait(timeout=min(0.2, interval_s))
                            continue
                        last_seq = frame.seq
                        header = (
                            b"--frame\r\n"
                            b"Content-Type: image/jpeg\r\n"
                            + f"Content-Length: {len(frame.jpeg_bytes)}\r\n\r\n".encode("ascii")
                        )
                        self.wfile.write(header)
                        self.wfile.write(frame.jpeg_bytes)
                        self.wfile.write(b"\r\n")
                        self.wfile.flush()
                        run_stop.wait(interval_s)
                except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
                    return

        return _Handler


class HttpCameraReader:
    """Read-only ``CameraReader`` fetching cached JPEG snapshots over HTTP.

    Connects to any :class:`CameraPreviewHttpServer` (or compatible ``/snapshot/{role}.jpg``
    endpoint) without opening camera hardware. Uses conservative local request-start
    timestamps adjusted by ``X-Frame-Age-Ms`` when present so timestamps stay valid across
    both local and LAN clocks.
    """

    def __init__(
        self,
        base_url: str,
        roles: Sequence[str],
        *,
        role_aliases: Mapping[str, str] | None = None,
        timeout_s: float = 1.0,
        max_bytes: int = DEFAULT_HTTP_CAMERA_MAX_BYTES,
        allow_missing_age_header: bool = True,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.base_url = _validate_http_base_url(base_url)
        clean_roles = tuple(str(r) for r in roles if _is_valid_role_segment(str(r)))
        if not clean_roles or len(clean_roles) != len(tuple(roles)):
            raise ValueError("roles must be a non-empty sequence of valid path-segment names")
        aliases = dict(role_aliases or {})
        for src, dst in aliases.items():
            if not (_is_valid_role_segment(src) and _is_valid_role_segment(dst)):
                raise ValueError(f"invalid role alias {src!r} -> {dst!r}")
        if timeout_s <= 0 or not math.isfinite(timeout_s):
            raise ValueError("timeout_s must be positive and finite")
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("max_bytes must be a positive integer")
        self._roles = clean_roles
        self._role_aliases = aliases
        self.timeout_s = float(timeout_s)
        self.max_bytes = int(max_bytes)
        self.allow_missing_age_header = bool(allow_missing_age_header)
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._last_seq: dict[str, int] = {}
        self._seq_mode: dict[str, str] = {}
        self._last_errors: dict[str, str] = {}

    def camera_roles(self) -> tuple[str, ...]:
        return self._roles

    def last_error(self, role: str) -> str | None:
        with self._lock:
            return self._last_errors.get(role)

    def latest_jpeg(self, role: str) -> CameraFrame | None:
        if not _is_valid_role_segment(role) or role not in self._roles:
            return None
        remote_role = self._role_aliases.get(role, role)
        encoded_role = quote(remote_role, safe="")
        url = f"{self.base_url}/snapshot/{encoded_role}.jpg"
        req = urllib.request.Request(url, method="GET")
        t_req = float(self._monotonic())
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                if getattr(resp, "status", 200) != 200:
                    raise RuntimeError(f"HTTP {getattr(resp, 'status', '?')}")
                ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if ctype != "image/jpeg":
                    raise RuntimeError(f"unexpected Content-Type {ctype!r}")
                raw_len = resp.headers.get("Content-Length")
                declared_len: int | None = None
                if raw_len is not None:
                    try:
                        declared_len = int(raw_len.strip())
                    except ValueError as exc:
                        raise RuntimeError(f"invalid Content-Length {raw_len!r}") from exc
                    if declared_len <= 0 or declared_len > self.max_bytes:
                        raise RuntimeError(
                            f"Content-Length {declared_len} outside (0, {self.max_bytes}]"
                        )
                body = resp.read(self.max_bytes + 1)
                if not body or len(body) > self.max_bytes:
                    raise RuntimeError("snapshot body empty or exceeded max_bytes")
                if declared_len is not None and len(body) != declared_len:
                    raise RuntimeError(
                        f"truncated snapshot body: got {len(body)} of {declared_len} bytes"
                    )
                raw_seq = resp.headers.get("X-Frame-Seq")
                raw_age_ms = resp.headers.get("X-Frame-Age-Ms")
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            OSError,
            RuntimeError,
            ValueError,
        ) as exc:
            with self._lock:
                self._last_errors[role] = str(exc)
            return None

        if raw_age_ms is not None:
            try:
                age_ms = float(raw_age_ms.strip())
            except ValueError:
                with self._lock:
                    self._last_errors[role] = f"invalid X-Frame-Age-Ms {raw_age_ms!r}"
                return None
            if not math.isfinite(age_ms) or age_ms < 0.0:
                with self._lock:
                    self._last_errors[role] = f"negative/non-finite X-Frame-Age-Ms {raw_age_ms!r}"
                return None
            monotonic_s = t_req - (age_ms / 1000.0)
        else:
            if not self.allow_missing_age_header:
                with self._lock:
                    self._last_errors[role] = "missing X-Frame-Age-Ms header"
                return None
            monotonic_s = t_req

        parsed_seq: int | None = None
        if raw_seq is not None:
            try:
                candidate = int(raw_seq.strip())
                if candidate >= 0:
                    parsed_seq = candidate
            except ValueError:
                parsed_seq = None
        with self._lock:
            mode = self._seq_mode.get(role)
            if mode is None:
                mode = "upstream" if parsed_seq is not None else "fallback"
                self._seq_mode[role] = mode
            if mode == "upstream":
                if parsed_seq is None:
                    self._last_errors[role] = "missing/invalid X-Frame-Seq after upstream seq"
                    return None
                seq = parsed_seq
                self._last_seq[role] = seq
            else:
                seq = self._last_seq.get(role, 0) + 1
                self._last_seq[role] = seq
            self._last_errors.pop(role, None)
        return CameraFrame(
            role=role,
            jpeg_bytes=body,
            seq=seq,
            monotonic_s=monotonic_s,
        )
