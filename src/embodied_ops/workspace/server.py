"""Unified aiohttp HTTP Workspace Server for embodied-AI robots."""

from __future__ import annotations

import asyncio
import gzip
import html
import mimetypes
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from aiohttp import web

from ..export_queue import IdleExportWorker
from .auth import AuthPolicy, NoAuth, require_same_origin
from .contracts import (
    CameraStreamProvider,
    CapabilityUnavailable,
    JsonObject,
    ServiceUnavailable,
    TaskLibraryProvider,
    TelemetryProvider,
    TwinProvider,
    WorkflowProvider,
    WorkspaceCapabilities,
)
from .proxies import mount_mjpeg_proxy, mount_skill_proxy

DEFAULT_ASSET_ROOT = Path(__file__).with_name("assets")
DEFAULT_MAX_BODY_BYTES = 256 * 1024
_NO_STORE = {"Cache-Control": "no-store"}
_GZIP_EXTS = frozenset({".glb", ".json", ".js", ".css", ".svg"})


@dataclass(frozen=True)
class WorkspaceConfig:
    """Configuration bundle for ``create_workspace_app`` and ``run_workspace``."""

    capabilities: WorkspaceCapabilities
    bind: str = "127.0.0.1"
    port: int = 8766
    asset_root: Path = DEFAULT_ASSET_ROOT
    extra_static_dir: Path | None = None
    extra_static_prefix: str = "/extra"
    favicon_path: Path | None = None
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES
    mjpeg_fps: float = 10.0
    skill_server_url: str | None = None
    mjpeg_proxy_urls: Mapping[str, str] | None = None
    csp_extra_directives: str | None = None


def _monogram_for_robot(robot_id: str, title: str) -> str:
    """Derive a crisp 2-character badge label from robot_id/title (e.g. OA, A1, G1)."""
    tokens = [tok for tok in re.split(r"[\s_\-]+", title.strip()) if tok]
    if tokens and len(tokens[-1]) <= 2 and any(ch.isdigit() for ch in tokens[-1]):
        return tokens[-1].upper()
    if len(tokens) >= 2:
        return (tokens[0][0] + tokens[1][0]).upper()
    if tokens:
        camel = re.findall(r"[A-Z][a-z0-9]*", tokens[0])
        if len(camel) >= 2:
            return (camel[0][0] + camel[1][0]).upper()
        return tokens[0][:2].upper()
    cleaned = re.sub(r"[^A-Za-z0-9]", "", robot_id)
    return (cleaned[:2] or "EO").upper()


def _default_favicon_svg(robot_id: str, title: str) -> bytes:
    label = html.escape(_monogram_for_robot(robot_id, title))
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        '<rect x="2" y="2" width="60" height="60" rx="14" fill="#18181b" stroke="#3f3f46" stroke-width="2.5"/>'
        '<circle cx="50" cy="14" r="4.5" fill="#10b981"/>'
        f'<text x="32" y="42" text-anchor="middle" fill="#fafafa" '
        'font-family="ui-sans-serif,system-ui,-apple-system,sans-serif" '
        f'font-size="26" font-weight="700" letter-spacing="-0.5">{label}</text>'
        "</svg>"
    )
    return svg.encode("utf-8")


def _json_error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status, headers=_NO_STORE)


async def _read_json_object(request: web.Request) -> JsonObject:
    try:
        payload = await request.json()
    except web.HTTPException:
        raise
    except Exception as exc:
        raise ValueError("Request body must be valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    return payload


def _call_error_response(exc: Exception) -> web.Response:
    if isinstance(exc, web.HTTPException):
        raise exc
    if isinstance(exc, CapabilityUnavailable):
        return _json_error(404, f"Capability unavailable: {exc}")
    if isinstance(exc, PermissionError):
        return _json_error(403, str(exc))
    if isinstance(exc, ServiceUnavailable):
        return _json_error(503, str(exc))
    if isinstance(exc, (ValueError, FileNotFoundError)):
        return _json_error(400, str(exc))
    if isinstance(exc, (RuntimeError, FileExistsError)):
        return _json_error(409, str(exc))
    return _json_error(500, f"{type(exc).__name__}: {exc}")


def create_workspace_app(
    config: WorkspaceConfig,
    *,
    auth: AuthPolicy | None = None,
    workflow: WorkflowProvider | None = None,
    telemetry: TelemetryProvider | None = None,
    cameras: CameraStreamProvider | None = None,
    task_library: TaskLibraryProvider | None = None,
    twin: TwinProvider | None = None,
    export_overview: Callable[[], JsonObject] | None = None,
    idle_export_worker: IdleExportWorker | None = None,
    extra_routes: Callable[[web.Application, AuthPolicy], None] | None = None,
    on_cleanup: Callable[[], None] | None = None,
) -> web.Application:
    """Create the unified ``aiohttp.web.Application`` workspace shell."""
    active_auth: AuthPolicy = auth if auth is not None else NoAuth()
    asset_root = Path(config.asset_root).resolve()
    gzip_cache: dict[Path, bytes] = {}
    gzip_lock = threading.Lock()

    @web.middleware
    async def security_headers(request: web.Request, handler):
        response = await handler(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    app = web.Application(
        client_max_size=int(config.max_body_bytes),
        middlewares=[security_headers, active_auth.middleware],
    )

    def _serve_file(base_dir: Path, rel_path: str, accept_encoding: str = "") -> web.StreamResponse:
        target = (base_dir / rel_path).resolve()
        if not target.is_relative_to(base_dir) or not target.is_file():
            raise web.HTTPNotFound(text="Asset not found")
        mime, _ = mimetypes.guess_type(target.name)
        content_type = mime or "application/octet-stream"
        if target.suffix == ".glb":
            content_type = "model/gltf-binary"
        headers: dict[str, str] = {}
        if target.name == "index.html":
            headers["Cache-Control"] = "no-store"
            if config.csp_extra_directives:
                headers["Content-Security-Policy"] = config.csp_extra_directives
        elif target.suffix in {".js", ".css", ".woff2", ".glb"}:
            headers["Cache-Control"] = "public, max-age=3600"
        if target.suffix in _GZIP_EXTS and "gzip" in accept_encoding.lower():
            with gzip_lock:
                compressed = gzip_cache.get(target)
                if compressed is None:
                    compressed = gzip.compress(target.read_bytes(), compresslevel=6)
                    gzip_cache[target] = compressed
            headers["Content-Encoding"] = "gzip"
            headers["Vary"] = "Accept-Encoding"
            return web.Response(body=compressed, content_type=content_type, headers=headers)
        return web.FileResponse(target, headers=headers)

    async def _page(request: web.Request) -> web.StreamResponse:
        index = asset_root / "index.html"
        if not index.is_file():
            return _json_error(503, f"Workspace web assets not built under {asset_root}")
        return _serve_file(asset_root, "index.html", request.headers.get("Accept-Encoding", ""))

    async def _health(_request: web.Request) -> web.Response:
        return web.json_response(
            {"ok": True, "robot_id": config.capabilities.robot_id},
            headers=_NO_STORE,
        )

    async def _capabilities(request: web.Request) -> web.Response:
        full = config.capabilities.to_dict()
        if active_auth.enabled and not active_auth.authenticated(request):
            # Expose only minimal branding on /login before authentication.
            return web.json_response(
                {
                    "robot_id": full["robot_id"],
                    "title": full["title"],
                    "subtitle": full["subtitle"],
                    "auth_enabled": True,
                },
                headers=_NO_STORE,
            )
        return web.json_response(full, headers=_NO_STORE)

    default_favicon = _default_favicon_svg(
        config.capabilities.robot_id,
        config.capabilities.title,
    )

    async def _favicon(_request: web.Request) -> web.StreamResponse:
        if config.favicon_path is not None and config.favicon_path.is_file():
            return web.FileResponse(config.favicon_path)
        for name in ("favicon.svg", "favicon.ico"):
            candidate = asset_root / name
            if candidate.is_file():
                return web.FileResponse(candidate)
        return web.Response(
            body=default_favicon,
            content_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    # Core routes
    app.router.add_get("/", _page)
    app.router.add_get("/index.html", _page)
    app.router.add_get("/health", _health)
    app.router.add_get("/api/capabilities", _capabilities)
    app.router.add_get("/favicon.ico", _favicon)
    app.router.add_get("/favicon.svg", _favicon)
    active_auth.mount_routes(app, _page)

    # Static SPA assets (/assets/* and legacy /workspace/assets/* alias)
    assets_dir = asset_root / "assets"
    if assets_dir.is_dir():

        async def _asset(request: web.Request) -> web.StreamResponse:
            return _serve_file(
                assets_dir,
                request.match_info["path"],
                request.headers.get("Accept-Encoding", ""),
            )

        app.router.add_get("/assets/{path:.+}", _asset)
        app.router.add_get("/workspace/assets/{path:.+}", _asset)

    # Support custom standalone asset roots that place panel.css / panel.js beside index.html
    for root_asset in ("panel.css", "panel.js"):
        if (asset_root / root_asset).is_file():

            def _make_root_asset(filename: str):
                async def _handler(request: web.Request) -> web.StreamResponse:
                    return _serve_file(
                        asset_root,
                        filename,
                        request.headers.get("Accept-Encoding", ""),
                    )

                return _handler

            app.router.add_get(f"/{root_asset}", _make_root_asset(root_asset))

    # Optional robot-specific static directory (e.g., OpenArm CAD .glb)
    if config.extra_static_dir is not None:
        extra_root = Path(config.extra_static_dir).resolve()
        extra_prefix = "/" + config.extra_static_prefix.strip("/")

        async def _extra_asset(request: web.Request) -> web.StreamResponse:
            return _serve_file(
                extra_root,
                request.match_info["path"],
                request.headers.get("Accept-Encoding", ""),
            )

        app.router.add_get(f"{extra_prefix}/{{path:.+}}", _extra_asset)

    # Workflow provider routes
    if workflow is not None:

        def _make_wf_get(fn: Callable[[], JsonObject]):
            async def _handler(_request: web.Request) -> web.Response:
                try:
                    return web.json_response(await asyncio.to_thread(fn), headers=_NO_STORE)
                except Exception as exc:
                    return _call_error_response(exc)

            return _handler

        def _make_wf_post(fn: Callable[[JsonObject], JsonObject]):
            async def _handler(request: web.Request) -> web.Response:
                require_same_origin(request, strict=active_auth.strict_origin)
                try:
                    payload = await _read_json_object(request)
                    result = await asyncio.to_thread(fn, payload)
                    return web.json_response(result, headers=_NO_STORE)
                except Exception as exc:
                    return _call_error_response(exc)

            return _handler

        app.router.add_get("/api/catalog", _make_wf_get(workflow.catalog))
        app.router.add_get("/api/status", _make_wf_get(workflow.status))
        app.router.add_post("/api/start", _make_wf_post(workflow.start))
        app.router.add_post("/api/input", _make_wf_post(workflow.send_input))
        app.router.add_post("/api/stop", _make_wf_post(workflow.stop))

        cam_health_fn = getattr(workflow, "camera_health", None)
        if callable(cam_health_fn):
            app.router.add_get("/api/camera-health", _make_wf_get(cam_health_fn))
        for route, attr in (
            ("/api/register", "register"),
            ("/api/config/template", "config_template"),
            ("/api/config/validate", "validate_config"),
            ("/api/config/create", "create_config"),
        ):
            fn = getattr(workflow, attr, None)
            if callable(fn):
                app.router.add_post(route, _make_wf_post(fn))

    # Telemetry provider routes
    if telemetry is not None:

        async def _state(_request: web.Request) -> web.Response:
            try:
                return web.json_response(
                    await asyncio.to_thread(telemetry.state), headers=_NO_STORE
                )
            except Exception as exc:
                return _call_error_response(exc)

        app.router.add_get("/api/state", _state)

        signals_fn = getattr(telemetry, "signals", None)
        if callable(signals_fn):

            async def _signals(request: web.Request) -> web.Response:
                try:
                    raw = request.query.get("after", "0")
                    after = int(raw)
                    if after < 0:
                        raise ValueError("after must be >= 0")
                    return web.json_response(
                        await asyncio.to_thread(signals_fn, after), headers=_NO_STORE
                    )
                except Exception as exc:
                    return _call_error_response(exc)

            app.router.add_get("/api/signals", _signals)

        devices_fn = getattr(telemetry, "devices", None)
        if callable(devices_fn):

            async def _devices(_request: web.Request) -> web.Response:
                try:
                    return web.json_response(await asyncio.to_thread(devices_fn), headers=_NO_STORE)
                except Exception as exc:
                    return _call_error_response(exc)

            app.router.add_get("/api/devices", _devices)

    # Camera routes: either direct CameraStreamProvider OR upstream MJPEG proxy
    if cameras is not None:
        frame_interval = 1.0 / max(1.0, float(config.mjpeg_fps))

        async def _camera_snapshot(request: web.Request) -> web.Response:
            role = request.match_info["role"]
            if role not in set(cameras.roles()):
                raise web.HTTPNotFound(text=f"unknown camera: {role}")
            now_s = monotonic()
            frame = await asyncio.to_thread(cameras.latest_frame, role, now_s)
            if frame is None:
                return _json_error(503, f"camera frame unavailable: {role}")
            age_ms = max(0.0, (now_s - float(frame.monotonic_s)) * 1000.0)
            return web.Response(
                body=frame.jpeg_bytes,
                content_type="image/jpeg",
                headers={
                    "Cache-Control": "no-store",
                    "X-Frame-Age-Ms": f"{age_ms:.2f}",
                    "X-Frame-Seq": str(frame.seq),
                },
            )

        async def _camera_mjpeg(request: web.Request) -> web.StreamResponse:
            role = request.match_info["role"]
            if role not in set(cameras.roles()):
                raise web.HTTPNotFound(text=f"unknown camera: {role}")
            stream = web.StreamResponse(
                headers={
                    "Content-Type": "multipart/x-mixed-replace; boundary=frame",
                    "Cache-Control": "no-store",
                }
            )
            await stream.prepare(request)
            last_seq: int | None = None
            try:
                while (
                    request.transport is not None
                    and not request.transport.is_closing()
                    and active_auth.authenticated(request)
                ):
                    frame = await asyncio.to_thread(cameras.latest_frame, role, monotonic())
                    if frame is not None and frame.seq != last_seq:
                        last_seq = frame.seq
                        jpg = frame.jpeg_bytes
                        header = (
                            f"--frame\r\nContent-Type: image/jpeg\r\n"
                            f"Content-Length: {len(jpg)}\r\n\r\n"
                        ).encode("ascii")
                        await stream.write(header + jpg + b"\r\n")
                    await asyncio.sleep(frame_interval)
            except (ConnectionResetError, asyncio.CancelledError):
                pass
            return stream

        app.router.add_get("/api/camera/{role}.jpg", _camera_snapshot)
        app.router.add_get("/camera/{role}", _camera_mjpeg)
    elif config.mjpeg_proxy_urls:
        mount_mjpeg_proxy(app, config.mjpeg_proxy_urls, auth=active_auth)

    # Optional Skill Server proxy
    if config.skill_server_url:
        mount_skill_proxy(
            app,
            config.skill_server_url,
            auth=active_auth,
            control_enabled=config.capabilities.control_enabled,
        )

    # Optional unified Collection Task Library (/api/collection/tasks)
    if task_library is not None:

        async def _list_tasks(_request: web.Request) -> web.Response:
            try:
                return web.json_response(
                    await asyncio.to_thread(task_library.list_tasks), headers=_NO_STORE
                )
            except Exception as exc:
                return _call_error_response(exc)

        async def _register_task(request: web.Request) -> web.Response:
            require_same_origin(request, strict=active_auth.strict_origin)
            try:
                payload = await _read_json_object(request)
                result = await asyncio.to_thread(task_library.register_task, payload)
                return web.json_response(result, headers=_NO_STORE)
            except Exception as exc:
                return _call_error_response(exc)

        app.router.add_get("/api/collection/tasks", _list_tasks)
        app.router.add_post("/api/collection/tasks", _register_task)

    # Optional unified Collection Export Queue overview (/api/collection/exports)
    if export_overview is not None:

        async def _export_overview(_request: web.Request) -> web.Response:
            try:
                payload = await asyncio.to_thread(export_overview)
                return web.json_response(payload, headers=_NO_STORE)
            except Exception as exc:
                return _call_error_response(exc)

        app.router.add_get("/api/collection/exports", _export_overview)

    # Optional unified idle background export worker
    if idle_export_worker is not None:
        _export_task_holder: list[asyncio.Task[None]] = []

        async def _idle_export_loop() -> None:
            while True:
                try:
                    is_idle = True
                    if workflow is not None:
                        snap = await asyncio.to_thread(workflow.status)
                        is_idle = not bool(snap.get("active"))
                    await asyncio.to_thread(idle_export_worker.tick, idle=is_idle)
                except asyncio.CancelledError:
                    break
                except Exception:
                    pass
                await asyncio.sleep(1.5)

        async def _start_export_worker(_app: web.Application) -> None:
            _export_task_holder.append(asyncio.create_task(_idle_export_loop()))

        async def _stop_export_worker(_app: web.Application) -> None:
            for task in _export_task_holder:
                task.cancel()
            if _export_task_holder:
                await asyncio.gather(*_export_task_holder, return_exceptions=True)
            await asyncio.to_thread(idle_export_worker.close)

        app.on_startup.append(_start_export_worker)
        app.on_cleanup.append(_stop_export_worker)

    # Optional unified 3D Twin IK/FK routes (/api/ik/solve, /api/fk/check)
    if twin is not None:

        async def _solve_ik(request: web.Request) -> web.Response:
            require_same_origin(request, strict=active_auth.strict_origin)
            try:
                payload = await _read_json_object(request)
                result = await asyncio.to_thread(twin.solve_ik, payload)
                return web.json_response(result, headers=_NO_STORE)
            except Exception as exc:
                return _call_error_response(exc)

        async def _check_fk(request: web.Request) -> web.Response:
            require_same_origin(request, strict=active_auth.strict_origin)
            try:
                payload = await _read_json_object(request)
                result = await asyncio.to_thread(twin.check_fk, payload)
                return web.json_response(result, headers=_NO_STORE)
            except Exception as exc:
                return _call_error_response(exc)

        app.router.add_post("/api/ik/solve", _solve_ik)
        app.router.add_post("/api/fk/check", _check_fk)

    # Robot-specific extension routes
    if extra_routes is not None:
        extra_routes(app, active_auth)

    if on_cleanup is not None:

        async def _cleanup_hook(_app: web.Application) -> None:
            await asyncio.to_thread(on_cleanup)

        app.on_cleanup.append(_cleanup_hook)

    return app


def run_workspace(
    config: WorkspaceConfig,
    *,
    auth: AuthPolicy | None = None,
    workflow: WorkflowProvider | None = None,
    telemetry: TelemetryProvider | None = None,
    cameras: CameraStreamProvider | None = None,
    task_library: TaskLibraryProvider | None = None,
    twin: TwinProvider | None = None,
    export_overview: Callable[[], JsonObject] | None = None,
    idle_export_worker: IdleExportWorker | None = None,
    extra_routes: Callable[[web.Application, AuthPolicy], None] | None = None,
    on_startup_message: str | None = None,
    on_cleanup: Callable[[], None] | None = None,
) -> int:
    """Start the unified aiohttp workspace server and block until shutdown."""
    app = create_workspace_app(
        config,
        auth=auth,
        workflow=workflow,
        telemetry=telemetry,
        cameras=cameras,
        task_library=task_library,
        twin=twin,
        export_overview=export_overview,
        idle_export_worker=idle_export_worker,
        extra_routes=extra_routes,
        on_cleanup=on_cleanup,
    )

    if on_startup_message:

        async def _announce(_app: web.Application) -> None:
            print(on_startup_message, flush=True)

        app.on_startup.append(_announce)

    web.run_app(
        app,
        host=config.bind,
        port=int(config.port),
        print=None,
        access_log=None,
        shutdown_timeout=2.0,
        handler_cancellation=True,
    )
    return 0


__all__ = [
    "DEFAULT_ASSET_ROOT",
    "DEFAULT_MAX_BODY_BYTES",
    "WorkspaceConfig",
    "create_workspace_app",
    "run_workspace",
]
