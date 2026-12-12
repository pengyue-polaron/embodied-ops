"""Reusable HTTP and MJPEG reverse proxies for WorkspaceServer."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping

from aiohttp import ClientError, ClientSession, ClientTimeout, web

from .auth import AuthPolicy, require_same_origin

_CLIENT_HOLDER_KEY = web.AppKey("embodied_workspace_http_client", list)


def ensure_http_client(app: web.Application) -> None:
    """Register one shared ``aiohttp.ClientSession`` lifecycle on ``app``."""
    if _CLIENT_HOLDER_KEY in app:
        return
    holder: list[ClientSession] = []
    app[_CLIENT_HOLDER_KEY] = holder

    async def _client_ctx(_application: web.Application):
        session = ClientSession()
        holder.append(session)
        try:
            yield
        finally:
            holder.clear()
            await session.close()

    app.cleanup_ctx.append(_client_ctx)


def _get_session(app: web.Application) -> ClientSession:
    return app[_CLIENT_HOLDER_KEY][0]


def mount_skill_proxy(
    app: web.Application,
    upstream_url: str,
    *,
    auth: AuthPolicy,
    control_enabled: bool = True,
    prefix: str = "/api/skills",
    read_timeout_s: float = 3.0,
    write_timeout_s: float = 120.0,
) -> None:
    """Proxy unified ``/api/skills/*`` calls to a local ``SkillHttpServer``."""
    ensure_http_client(app)
    base = upstream_url.rstrip("/")
    clean_prefix = "/" + prefix.strip("/")

    async def _proxy_json_get(upstream_path: str) -> web.Response:
        session = _get_session(app)
        try:
            async with session.get(
                f"{base}{upstream_path}",
                timeout=ClientTimeout(total=read_timeout_s),
                headers={"Cache-Control": "no-store"},
            ) as resp:
                body = await resp.read()
                return web.Response(
                    status=resp.status,
                    body=body,
                    content_type=resp.content_type or "application/json",
                    headers={"Cache-Control": "no-store"},
                )
        except (ClientError, TimeoutError, OSError):
            return web.json_response(
                {"ok": False, "online": False, "error": "Skill server unavailable"},
                status=503,
                headers={"Cache-Control": "no-store"},
            )

    async def _proxy_json_post(request: web.Request, upstream_path: str) -> web.Response:
        if not control_enabled:
            return web.json_response(
                {"ok": False, "error": "Skill controls are disabled"},
                status=403,
                headers={"Cache-Control": "no-store"},
            )
        require_same_origin(request, strict=auth.strict_origin)
        raw_body = await request.read()
        session = _get_session(app)
        try:
            async with session.post(
                f"{base}{upstream_path}",
                data=raw_body or b"{}",
                timeout=ClientTimeout(total=write_timeout_s),
                headers={
                    "Content-Type": "application/json",
                    "Cache-Control": "no-store",
                },
            ) as resp:
                body = await resp.read()
                return web.Response(
                    status=resp.status,
                    body=body,
                    content_type=resp.content_type or "application/json",
                    headers={"Cache-Control": "no-store"},
                )
        except (ClientError, TimeoutError, OSError):
            return web.json_response(
                {"ok": False, "online": False, "error": "Skill server unavailable"},
                status=503,
                headers={"Cache-Control": "no-store"},
            )

    async def _health(_request: web.Request) -> web.Response:
        return await _proxy_json_get("/health")

    async def _state(_request: web.Request) -> web.Response:
        return await _proxy_json_get("/api/state")

    async def _catalog(_request: web.Request) -> web.Response:
        return await _proxy_json_get("/api/skills/catalog")

    async def _camera(request: web.Request) -> web.Response:
        role = request.match_info["role"]
        session = _get_session(app)
        try:
            async with session.get(
                f"{base}/api/camera/{role}.jpg",
                timeout=ClientTimeout(total=read_timeout_s),
            ) as resp:
                body = await resp.read()
                headers = {"Cache-Control": "no-store"}
                for key in ("X-Frame-Age-Ms", "X-Frame-Seq"):
                    val = resp.headers.get(key)
                    if val is not None:
                        headers[key] = val
                return web.Response(
                    status=resp.status,
                    body=body,
                    content_type=resp.content_type or "image/jpeg",
                    headers=headers,
                )
        except (ClientError, TimeoutError, OSError):
            return web.json_response(
                {"ok": False, "error": "Skill camera unavailable"},
                status=503,
                headers={"Cache-Control": "no-store"},
            )

    async def _invoke(request: web.Request) -> web.Response:
        return await _proxy_json_post(request, "/api/skills/invoke")

    async def _stop(request: web.Request) -> web.Response:
        return await _proxy_json_post(request, "/api/skills/stop")

    app.router.add_get(f"{clean_prefix}/health", _health)
    app.router.add_get(f"{clean_prefix}/state", _state)
    app.router.add_get(f"{clean_prefix}/catalog", _catalog)
    app.router.add_get(f"{clean_prefix}/camera/{{role}}.jpg", _camera)
    app.router.add_post(f"{clean_prefix}/invoke", _invoke)
    app.router.add_post(f"{clean_prefix}/stop", _stop)


def mount_mjpeg_proxy(
    app: web.Application,
    upstream_urls: Mapping[str, str],
    *,
    auth: AuthPolicy,
) -> None:
    """Proxy upstream MJPEG camera streams onto ``GET /camera/{role}``."""
    ensure_http_client(app)
    routes = dict(upstream_urls)

    async def _camera(request: web.Request) -> web.StreamResponse:
        role = request.match_info["role"]
        upstream = routes.get(role)
        if upstream is None:
            raise web.HTTPNotFound(text=f"unknown camera: {role}")
        session = _get_session(app)
        try:
            resp_ctx = session.get(
                upstream,
                timeout=ClientTimeout(total=None, sock_connect=5.0, sock_read=10.0),
            )
            upstream_resp = await resp_ctx.__aenter__()
        except (ClientError, TimeoutError, OSError) as exc:
            raise web.HTTPBadGateway(text=f"camera stream unavailable: {role}") from exc

        try:
            if upstream_resp.status != 200:
                raise web.HTTPBadGateway(text=f"camera stream returned {upstream_resp.status}")
            content_type = upstream_resp.headers.get(
                "Content-Type", "multipart/x-mixed-replace; boundary=frame"
            )
            stream = web.StreamResponse(
                headers={
                    "Content-Type": content_type,
                    "Cache-Control": "no-store",
                }
            )
            await stream.prepare(request)
            try:
                async for chunk in upstream_resp.content.iter_chunked(32768):
                    if (
                        request.transport is None
                        or request.transport.is_closing()
                        or not auth.authenticated(request)
                    ):
                        break
                    await stream.write(chunk)
            except (ConnectionResetError, asyncio.CancelledError):
                pass
            return stream
        finally:
            await resp_ctx.__aexit__(None, None, None)

    app.router.add_get("/camera/{role}", _camera)


__all__ = [
    "ensure_http_client",
    "mount_mjpeg_proxy",
    "mount_skill_proxy",
]
