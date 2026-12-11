"""Integration tests for the unified aiohttp WorkspaceServer, auth, and proxies."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from embodied_ops import CollectionTaskLibrary
from embodied_ops.operator_panel import (
    PANEL_CATALOG_SCHEMA_VERSION,
    OperatorPanelApplication,
    PanelCapabilities,
    WorkflowLaunch,
    standard_panel_product,
)
from embodied_ops.runtime import CameraFrame
from embodied_ops.skills import SkillHttpServer, SkillRegistry, SkillSpec
from embodied_ops.workspace import (
    CameraDescriptor,
    CameraReaderStreamAdapter,
    CatalogTaskLibraryProvider,
    LocalWorkflowProvider,
    NoAuth,
    PasswordCookieAuth,
    WorkspaceCapabilities,
    WorkspaceConfig,
    create_workspace_app,
    provision_credentials,
    set_password,
)


def _make_static_assets(root: Path) -> None:
    (root / "assets").mkdir(parents=True, exist_ok=True)
    (root / "index.html").write_text("<html><body>unified-ui</body></html>", encoding="utf-8")
    (root / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")


class _StubAdapter:
    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root
        self.capabilities = PanelCapabilities()

    def catalog(self) -> dict:
        return {
            "schema_version": PANEL_CATALOG_SCHEMA_VERSION,
            "product": standard_panel_product("DemoBot"),
            "cameras": [],
            "camera_controls": [],
            "workflows": [],
            "registrations": [],
            "configuration_types": [],
            "configuration_groups": [],
        }

    def build_launch(self, workflow: str, values: dict) -> WorkflowLaunch:
        raise ValueError(f"unsupported {workflow}: {values}")


class _StubTelemetry:
    def state(self) -> dict:
        return {"robot_live": True, "mode": "test"}

    def signals(self, after: int) -> dict:
        return {
            "joints": ["j1"],
            "oldest": 1,
            "latest": 2,
            "samples": [] if after >= 2 else [[2, 1.0, [[0.1]], [[0.5]]]],
        }

    def devices(self) -> dict:
        return {"leader": True, "follower": True}


class _StubCameraReader:
    def camera_roles(self) -> tuple[str, ...]:
        return ("agent",)

    def latest_jpeg(self, role: str) -> CameraFrame | None:
        if role != "agent":
            return None
        return CameraFrame(
            role="agent",
            jpeg_bytes=b"\xff\xd8\xff\xe0DEMO\xff\xd9",
            seq=42,
            monotonic_s=time.monotonic(),
        )


def test_workspace_core_routes_cameras_and_gzip_extra_assets(tmp_path: Path) -> None:
    assets = tmp_path / "assets_root"
    extra = tmp_path / "extra_static"
    _make_static_assets(assets)
    extra.mkdir()
    (extra / "robot.glb").write_bytes(b"glTF" + b"\x00" * 512)
    (tmp_path / "secret.txt").write_text("nope", encoding="utf-8")

    wf_app = OperatorPanelApplication(_StubAdapter(tmp_path))
    cfg = WorkspaceConfig(
        capabilities=WorkspaceCapabilities(
            robot_id="openarm",
            title="OpenArm",
            features=("operations", "signals", "cameras", "twin_3d"),
            cameras=(CameraDescriptor("agent", "Agent View"),),
            viewer_3d="three_glb",
            model_asset_url="/extra/robot.glb",
        ),
        asset_root=assets,
        extra_static_dir=extra,
    )
    app = create_workspace_app(
        cfg,
        auth=NoAuth(),
        workflow=LocalWorkflowProvider(wf_app),
        telemetry=_StubTelemetry(),
        cameras=CameraReaderStreamAdapter(_StubCameraReader(), max_age_s=2.0),
    )

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            r = await client.get("/health")
            assert r.status == 200
            assert (await r.json()) == {"ok": True, "robot_id": "openarm"}

            r = await client.get("/api/capabilities")
            assert r.status == 200
            caps = await r.json()
            assert caps["viewer_3d"] == "three_glb"
            assert caps["cameras"] == [{"id": "agent", "label": "Agent View"}]

            r = await client.get("/api/state")
            assert r.status == 200
            assert (await r.json())["robot_live"] is True

            r = await client.get("/api/signals?after=1")
            assert r.status == 200
            assert (await r.json())["latest"] == 2

            r = await client.get("/api/signals?after=-5")
            assert r.status == 400

            r = await client.get("/api/devices")
            assert r.status == 200
            assert (await r.json()) == {"leader": True, "follower": True}

            r = await client.get("/api/camera/agent.jpg")
            assert r.status == 200
            assert (await r.read()).startswith(b"\xff\xd8")
            assert r.headers["X-Frame-Seq"] == "42"
            assert float(r.headers["X-Frame-Age-Ms"]) >= 0.0

            # Gzip extra static + path traversal containment
            r = await client.get("/extra/robot.glb", headers={"Accept-Encoding": "gzip"})
            assert r.status == 200
            assert r.headers.get("Content-Encoding") == "gzip"
            assert (await r.read()).startswith(b"glTF")

            r = await client.get("/extra/../secret.txt")
            assert r.status == 404

            # Cross-origin browser POST must be rejected even under NoAuth
            r = await client.post(
                "/api/stop",
                json={"run_id": "x"},
                headers={"Origin": "https://evil.example"},
            )
            assert r.status == 403

    asyncio.run(_run())


def test_workspace_password_auth_lifecycle(tmp_path: Path) -> None:
    assets = tmp_path / "assets_root"
    auth_dir = tmp_path / "web_auth"
    _make_static_assets(assets)
    provision_credentials(auth_dir)
    set_password(auth_dir, "initial-secret-1234")

    cfg = WorkspaceConfig(
        capabilities=WorkspaceCapabilities(
            robot_id="galaxea_a1",
            title="Galaxea A1",
            auth_enabled=True,
        ),
        asset_root=assets,
    )
    auth = PasswordCookieAuth(auth_dir, cookie_name="a1-workspace", workspace_label="A1 workspace")
    app = create_workspace_app(cfg, auth=auth, telemetry=_StubTelemetry())

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            origin = f"http://{client.host}:{client.port}"

            # Unauthenticated / redirects to /login; /api/state returns 401
            r = await client.get("/", allow_redirects=False)
            assert r.status == 303 and r.headers["Location"] == "/login"

            r = await client.get("/api/state")
            assert r.status == 401

            # /api/capabilities returns minimal branding only before auth
            r = await client.get("/api/capabilities")
            assert r.status == 200
            caps = await r.json()
            assert caps == {
                "robot_id": "galaxea_a1",
                "title": "Galaxea A1",
                "subtitle": "",
                "auth_enabled": True,
            }

            # Missing Origin on login rejected
            r = await client.post(
                "/login", data={"password": "initial-secret-1234"}, allow_redirects=False
            )
            assert r.status == 403

            # Valid login sets HttpOnly cookie and grants full API access
            r = await client.post(
                "/login",
                data={"password": "initial-secret-1234", "remember": "1"},
                headers={"Origin": origin},
                allow_redirects=False,
            )
            assert r.status == 303 and r.headers["Location"] == "/"

            r = await client.get("/api/state")
            assert r.status == 200
            assert (await r.json())["robot_live"] is True

            # Password change succeeds and rotates session
            r = await client.post(
                "/api/password",
                json={"current": "initial-secret-1234", "new": "updated-secret-5678"},
                headers={"Origin": origin},
            )
            assert r.status == 200
            assert (await r.json())["changed"] is True

            # Logout revokes session
            r = await client.post("/logout", headers={"Origin": origin}, allow_redirects=False)
            assert r.status == 303
            r = await client.get("/api/state")
            assert r.status == 401

    asyncio.run(_run())


class _StubTwin:
    def solve_ik(self, payload: dict) -> dict:
        return {
            "ok": True,
            "converged": True,
            "arm": str(payload.get("arm", "arm")),
            "q_rad": [0.1, 0.2, 0.3],
            "tcp": {"position": list(payload["position"]), "quat_wxyz": [1, 0, 0, 0]},
            "pos_err_mm": 0.2,
            "rot_err_deg": 0.1,
            "link_poses": {"base_link": [0, 0, 0, 1, 0, 0, 0]},
        }

    def check_fk(self, payload: dict) -> dict:
        return {
            "ok": True,
            "arms": {
                k: {"tcp": {"position": [0.3, 0.0, 0.4], "quat_wxyz": [1, 0, 0, 0]}}
                for k in payload.get("arms", {})
            },
            "link_poses": {"base_link": [0, 0, 0, 1, 0, 0, 0]},
        }


def test_workspace_skill_proxy_task_library_and_twin_routes(tmp_path: Path) -> None:
    assets = tmp_path / "assets_root"
    _make_static_assets(assets)
    (tmp_path / "configs" / "tasks").mkdir(parents=True)

    reg = SkillRegistry(robot_id="demo")
    reg.register(
        SkillSpec(name="ping", description="Ping", access="read"),
        lambda args, _ctx: {"ok": True, "echo": args.get("msg", "hi")},
    )
    skill_srv = SkillHttpServer(
        reg,
        host="127.0.0.1",
        port=0,
        health_provider=lambda: {"ok": True, "robot_id": "demo", "backend": "dryrun"},
        camera_reader=_StubCameraReader(),
    )
    skill_srv.start()

    library = CollectionTaskLibrary(tmp_path)

    async def _run() -> None:
        cfg = WorkspaceConfig(
            capabilities=WorkspaceCapabilities(
                robot_id="demo",
                title="Demo",
                features=("collection", "skills", "twin_3d"),
                viewer_3d="three_glb",
            ),
            asset_root=assets,
            skill_server_url=skill_srv.url,
        )
        app = create_workspace_app(
            cfg,
            auth=NoAuth(),
            task_library=CatalogTaskLibraryProvider(library),
            twin=_StubTwin(),
        )
        async with TestClient(TestServer(app)) as client:
            r = await client.get("/api/skills/health")
            assert r.status == 200
            assert (await r.json())["robot_id"] == "demo"

            r = await client.get("/api/skills/catalog")
            assert r.status == 200
            assert (await r.json())["skills"][0]["name"] == "ping"

            r = await client.post(
                "/api/skills/invoke",
                json={"skill": "ping", "arguments": {"msg": "hello"}},
            )
            assert r.status == 200
            body = await r.json()
            assert body["ok"] is True and body["echo"] == "hello"

            r = await client.get("/api/skills/camera/agent.jpg")
            assert r.status == 200
            assert (await r.read()).startswith(b"\xff\xd8")

            # Shared TaskLibrary routes
            r = await client.get("/api/collection/tasks")
            assert r.status == 200
            assert (await r.json()) == {"tasks": []}

            r = await client.post("/api/collection/tasks", json={"task_name": "Pick up the apple"})
            assert r.status == 200
            created = await r.json()
            assert len(created["tasks"]) == 1
            assert created["tasks"][0]["prompt"] == "Pick up the apple"
            assert created["task_id"] == created["tasks"][0]["id"]

            # Shared 3D Twin IK/FK routes
            r = await client.post(
                "/api/ik/solve",
                json={"arm": "arm", "position": [0.3, 0.1, 0.4]},
            )
            assert r.status == 200
            ik = await r.json()
            assert ik["ok"] is True and ik["arm"] == "arm"

            r = await client.post("/api/fk/check", json={"arms": {"arm": [0.0, 0.1, 0.2]}})
            assert r.status == 200
            fk = await r.json()
            assert fk["ok"] is True and "arm" in fk["arms"]

    try:
        asyncio.run(_run())
    finally:
        skill_srv.close()


def test_workspace_skill_proxy_returns_503_when_offline(tmp_path: Path) -> None:
    assets = tmp_path / "assets_root"
    _make_static_assets(assets)
    cfg = WorkspaceConfig(
        capabilities=WorkspaceCapabilities(robot_id="demo", title="Demo"),
        asset_root=assets,
        skill_server_url="http://127.0.0.1:1",
    )
    app = create_workspace_app(cfg, auth=NoAuth())

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            r = await client.get("/api/skills/health")
            assert r.status == 503
            body = await r.json()
            assert body["ok"] is False and body["online"] is False

    asyncio.run(_run())


def test_local_workflow_stop_hook_skips_stale_run_id_and_serves_root_panel_assets(
    tmp_path: Path,
) -> None:
    assets = tmp_path / "demo_assets"
    assets.mkdir()
    (assets / "index.html").write_text("<html>demo</html>", encoding="utf-8")
    (assets / "panel.css").write_text("body { color: #000; }", encoding="utf-8")
    (assets / "panel.js").write_text("console.log('demo');", encoding="utf-8")

    hook_calls: list[dict] = []
    wf_app = OperatorPanelApplication(_StubAdapter(tmp_path))
    cfg = WorkspaceConfig(
        capabilities=WorkspaceCapabilities(robot_id="demo", title="Demo"),
        asset_root=assets,
    )
    app = create_workspace_app(
        cfg,
        auth=NoAuth(),
        workflow=LocalWorkflowProvider(wf_app, on_before_stop=hook_calls.append),
    )

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            r = await client.get("/panel.css")
            assert r.status == 200 and "color" in await r.text()
            r = await client.get("/panel.js")
            assert r.status == 200 and "demo" in await r.text()

            r = await client.post("/api/stop", json={"run_id": "stale-run-id"})
            assert r.status in {200, 409}
            assert hook_calls == []

    asyncio.run(_run())
