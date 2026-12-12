"""Pluggable authentication and same-origin CSRF protection for WorkspaceServer."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Awaitable, Callable
from functools import partial
from hashlib import sha256
from pathlib import Path
from time import monotonic, time
from typing import Protocol, runtime_checkable

from aiohttp import web

from embodied_ops.artifacts import atomic_write_json, read_json_object

from .credentials import (
    AUTH_DIRECTORY,
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    PASSWORD_FILE,
    SECONDARY_PASSWORD_FILE,
    change_password,
    verify_password,
)

_SESSION_DURATION_S = 8 * 60 * 60
_REMEMBER_DURATION_S = 7 * 24 * 60 * 60
_REMEMBER_FILE = f"{AUTH_DIRECTORY}/remembered-sessions.json"
_MAX_SESSIONS = 32
_PUBLIC_ROUTES = frozenset(
    {"/login", "/health", "/favicon.ico", "/favicon.svg", "/api/capabilities"}
)
_PUBLIC_ASSET_PREFIXES = ("/assets/", "/workspace/assets/")


def require_same_origin(request: web.Request, *, strict: bool = True) -> None:
    """Reject cross-origin mutating requests and WebSocket upgrades."""
    origin = request.headers.get("Origin")
    if origin is None:
        if strict:
            raise web.HTTPForbidden(text="Use the workspace from its own browser origin")
        return
    expected = f"{request.scheme}://{request.host}"
    if origin != expected:
        raise web.HTTPForbidden(text="Use the workspace from its own browser origin")


def _token_digest(token: str) -> str:
    return sha256(token.encode("utf-8", errors="surrogatepass")).hexdigest()


@runtime_checkable
class AuthPolicy(Protocol):
    """Authentication middleware and route hook for ``WorkspaceServer``."""

    @property
    def enabled(self) -> bool: ...

    @property
    def strict_origin(self) -> bool: ...

    def authenticated(self, request: web.Request) -> bool: ...

    async def middleware(
        self,
        request: web.Request,
        handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
    ) -> web.StreamResponse: ...

    def mount_routes(
        self,
        app: web.Application,
        page_handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
    ) -> None: ...


class NoAuth:
    """Open local/trusted-LAN policy (still blocks cross-origin browser CSRF)."""

    @property
    def enabled(self) -> bool:
        return False

    @property
    def strict_origin(self) -> bool:
        return False

    def authenticated(self, request: web.Request) -> bool:
        _ = request
        return True

    @web.middleware
    async def middleware(
        self,
        request: web.Request,
        handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
    ) -> web.StreamResponse:
        return await handler(request)

    def mount_routes(
        self,
        app: web.Application,
        page_handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
    ) -> None:
        _ = (app, page_handler)


class PasswordCookieAuth:
    """Cookie-session password auth compatible with scrypt credential directories."""

    def __init__(
        self,
        directory: Path,
        *,
        cookie_name: str = "embodied-workspace",
        workspace_label: str = "workspace",
    ) -> None:
        self.directory = Path(directory)
        self.cookie_name = cookie_name
        self.workspace_label = workspace_label
        self.sessions: dict[str, float] = {}
        self.password_generation = self._password_generation()
        self.remembered = self._load_remembered()
        self.password_check = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return True

    @property
    def strict_origin(self) -> bool:
        return True

    def authenticated(self, request: web.Request) -> bool:
        token = request.cookies.get(self.cookie_name)
        if token is None:
            return False
        expiry = self.sessions.get(token, 0.0)
        if expiry > monotonic():
            return True
        self.sessions.pop(token, None)
        return self.remembered.get(_token_digest(token), 0) > time()

    @web.middleware
    async def middleware(
        self,
        request: web.Request,
        handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
    ) -> web.StreamResponse:
        public_asset = request.method in {"GET", "HEAD"} and any(
            request.path.startswith(prefix) for prefix in _PUBLIC_ASSET_PREFIXES
        )
        if (
            request.path not in _PUBLIC_ROUTES
            and not public_asset
            and not self.authenticated(request)
        ):
            if request.method == "GET" and request.path == "/":
                raise web.HTTPSeeOther("/login")
            raise web.HTTPUnauthorized(text=f"Sign in to the {self.workspace_label}")
        return await handler(request)

    def mount_routes(
        self,
        app: web.Application,
        page_handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
    ) -> None:
        app.router.add_get("/login", self._login_page(page_handler))
        app.router.add_post("/login", self.login)
        app.router.add_post("/logout", self.logout)
        app.router.add_post("/api/password", self.password)

    def _login_page(self, page_handler: Callable[[web.Request], Awaitable[web.StreamResponse]]):
        async def _handle(request: web.Request) -> web.StreamResponse:
            if self.authenticated(request):
                raise web.HTTPSeeOther("/")
            return await page_handler(request)

        return _handle

    async def login(self, request: web.Request) -> web.StreamResponse:
        require_same_origin(request, strict=True)
        form = await request.post()
        password = form.get("password", "")
        if not isinstance(password, str) or not await self._verify(password):
            raise web.HTTPSeeOther("/login?invalid=1")
        self._forget(request.cookies.get(self.cookie_name, ""))
        raise self._authenticate(web.HTTPSeeOther("/"), remember=form.get("remember") == "1")

    async def password(self, request: web.Request) -> web.StreamResponse:
        require_same_origin(request, strict=True)
        try:
            payload = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest(text="Invalid password request") from None
        if not isinstance(payload, dict) or set(payload) != {"current", "new"}:
            raise web.HTTPBadRequest(text="Invalid password request")
        current, new = payload["current"], payload["new"]
        if (
            not isinstance(current, str)
            or not isinstance(new, str)
            or not MIN_PASSWORD_LENGTH <= len(new) <= MAX_PASSWORD_LENGTH
        ):
            return web.json_response(
                {"error": f"Use {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters."},
                status=400,
            )
        if not await self._verify(current, replacement=new):
            return web.json_response({"error": "Current password is incorrect."}, status=403)
        self.sessions.clear()
        self.remembered.clear()
        self.password_generation = self._password_generation()
        self._persist_remembered({})
        return self._authenticate(web.json_response({"changed": True}))

    async def logout(self, request: web.Request) -> web.StreamResponse:
        require_same_origin(request, strict=True)
        self._forget(request.cookies.get(self.cookie_name, ""))
        response = web.HTTPSeeOther("/login")
        response.set_cookie(
            self.cookie_name,
            "",
            max_age=0,
            path="/",
            httponly=True,
            samesite="Strict",
        )
        raise response

    async def _verify(self, password: str, *, replacement: str | None = None) -> bool:
        if self.password_check.locked():
            raise web.HTTPTooManyRequests(text="Wait before trying again")
        async with self.password_check:
            check = (
                partial(verify_password, self.directory, password)
                if replacement is None
                else partial(change_password, self.directory, password, replacement)
            )
            if await asyncio.to_thread(check):
                return True
            await asyncio.sleep(0.5)
            return False

    def _password_generation(self) -> str:
        try:
            primary = (self.directory / PASSWORD_FILE).read_bytes()
            try:
                secondary = (self.directory / SECONDARY_PASSWORD_FILE).read_bytes()
            except FileNotFoundError:
                return sha256(primary).hexdigest()
            return sha256(primary + b"\0" + secondary).hexdigest()
        except OSError:
            return ""

    def _load_remembered(self) -> dict[str, int]:
        try:
            record = read_json_object(self.directory / _REMEMBER_FILE)
        except (OSError, ValueError):
            return {}
        if (
            not self.password_generation
            or record.get("password_generation") != self.password_generation
            or not isinstance(record.get("sessions"), dict)
        ):
            return {}
        now = int(time())
        return {
            key: expiry
            for key, expiry in record["sessions"].items()
            if len(key) == 64 and type(expiry) is int and expiry > now
        }

    def _persist_remembered(self, sessions: dict[str, int]) -> None:
        if not self.password_generation:
            raise web.HTTPServiceUnavailable(text="Remembered logins are unavailable")
        try:
            atomic_write_json(
                self.directory / _REMEMBER_FILE,
                {
                    "password_generation": self.password_generation,
                    "sessions": sessions,
                },
            )
        except (OSError, ValueError) as exc:
            raise web.HTTPServiceUnavailable(text="Could not update remembered logins") from exc
        self.remembered = sessions

    def _forget(self, token: str) -> None:
        self.sessions.pop(token, None)
        digest = _token_digest(token)
        if digest in self.remembered:
            remaining = {k: v for k, v in self.remembered.items() if k != digest}
            try:
                self._persist_remembered(remaining)
            except web.HTTPServiceUnavailable:
                self.remembered = remaining

    def _authenticate(
        self, response: web.StreamResponse, *, remember: bool = False
    ) -> web.StreamResponse:
        now_mono = monotonic()
        self.sessions = {k: v for k, v in self.sessions.items() if v > now_mono}
        while len(self.sessions) >= _MAX_SESSIONS:
            self.sessions.pop(next(iter(self.sessions)))
        token = secrets.token_urlsafe(32)
        if remember:
            now_wall = int(time())
            active = {k: v for k, v in self.remembered.items() if v > now_wall}
            while len(active) >= _MAX_SESSIONS:
                active.pop(next(iter(active)))
            active[_token_digest(token)] = now_wall + _REMEMBER_DURATION_S
            self._persist_remembered(active)
            response.set_cookie(
                self.cookie_name,
                token,
                max_age=_REMEMBER_DURATION_S,
                path="/",
                httponly=True,
                samesite="Strict",
            )
        else:
            self.sessions[token] = now_mono + _SESSION_DURATION_S
            response.set_cookie(
                self.cookie_name,
                token,
                path="/",
                httponly=True,
                samesite="Strict",
            )
        return response


__all__ = [
    "AuthPolicy",
    "NoAuth",
    "PasswordCookieAuth",
    "require_same_origin",
]
