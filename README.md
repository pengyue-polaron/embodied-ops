<h1 align="center">embodied-ops</h1>

<p align="center">
  Zero-dependency operational workflows, runtime contracts, guarded skills, and inference leases for embodied AI.
</p>

<p align="center">
  <a href="LICENSE"><img alt="Apache-2.0 License" src="https://img.shields.io/badge/License-Apache--2.0-blue.svg"></a>
</p>

`embodied-ops` is the hardware-independent shared layer sitting above robot and
policy adapters (used by **OpenArm Runtime**, **Galaxea A1 Runtime**, and
**Unitree G1 Runtime**). It
provides a consistent CLI vocabulary, collection & task workflows, deterministic
evaluation, atomic artifacts, an adapter-driven Operator Panel, multi-arm
runtime snapshots & camera previews, unified HTTP/MCP guarded skills, and
ownership-safe inference leases. **The core package has zero mandatory runtime
dependencies** (pure Python standard library).

## Install

```bash
python -m pip install embodied-ops

# Only when using the Hugging Face artifact provider
python -m pip install "embodied-ops[huggingface]"

# Shared LeRobot v3 validation and v3-to-v2.1 conversion
python -m pip install "embodied-ops[lerobot-dataset]"

# Source-neutral Cartesian teleoperation over ZeroMQ
python -m pip install "embodied-ops[teleop-zmq]"

# Unified aiohttp Web Workspace + React 19 UI
python -m pip install "embodied-ops[web]"
```

## Scope

| Area | Package / Module | Public contract |
| --- | --- | --- |
| Runtime observation | `embodied_ops.runtime` | Multi-arm `ArmSpec` / `ArmSample` / `RobotSnapshot` (radians, per-arm `seq` & `monotonic_s`, freshness & pair-skew checks), `validate_finite_vector`, `CameraFrame` / `CameraReader` / `FreshCameraReader` (`camera.py`), `ThreadedCameraPreviewServer` (`camera_preview.py`), and stdlib `CameraPreviewHttpServer` (`/healthz`, `/{role}.mjpg`, `/snapshot/{role}.jpg`) + strict `HttpCameraReader` (`camera_http.py`) |
| Guarded skills & MCP | `embodied_ops.skills` | Single-source `SkillRegistry`, atomic `SkillExecutionGate` (per-invocation `CancellationToken`, `stop_generation` epochs, `run_exclusive()`), stdlib `SkillHttpServer` + `run_skill_http_server` (`/healthz`, `/api/skills/{catalog,invoke,stop}`, `/api/camera/{role}.jpg`, plus robot routes), and bounded-pool `SkillMcpBridge` with dedicated stop fast-path |
| Inference lifecycle | `embodied_ops.inference` | `InferenceEndpoint`, ownership-safe `ManagedInferenceLease` & `ManagedResource` (borrowed-resource preservation, rollback preserving primary exceptions), and strict stdlib `GraspGenHttpClient` |
| CLI | `embodied_ops.console` | Stable `INFO`/`STEP`/`PASS`/`WARN`/`FAIL` presentation, shared hardware-check tables, human/JSON dataset reports, and live status lines |
| Collection | `embodied_ops.collection` | Standard session/capture wording, Enter-to-Start/Save/Discard/Quit actions, reset-point policy, streaming leading-stillness trimming, portable experiment IDs, freshness and pair-skew checks |
| Tasks & Evaluation | `embodied_ops.task_registry`, `evaluation` | Strict create-only JSON prompt catalogs, number/id/exact-prompt selection, deterministic `EvaluationPlan` slots, and portable progress summaries |
| Artifacts | `embodied_ops.artifacts`, `artifact_store` | Atomic directory/file publication, exact manifests, verified Hugging Face retrieval, contract digests, and pinned code environments |
| Operator Panel & Workspace | `embodied_ops.operator_panel`, `embodied_ops.workspace`, `embodied_ops.export_queue` | Versioned catalog/form/event/workflow-status schemas, unified `aiohttp` Web Workspace + packaged React 19 / Three.js UI + dynamic robot SVG favicon, `IdleExportWorker` + `run_export_job`/`run_export_cli`, minimal `PanelAdapter`, normalized camera health, exclusive owned-process supervision, run-scoped terminal/button input gates |
| Teleoperation | `embodied_ops.teleop` | Source-neutral target/status/feedback/command/episode schemas, lossy latest-state ZMQ PUB/SUB, idempotent commands, shared `CartesianClutchMapper` & `CartesianTargetGuard`, atomic manifests |
| Dataset interoperability | `embodied_ops.datasets` (`direct`, `lerobot`) | Atomic `AtomicLeRobotEpisode` staging/hardlink/commit transactions, LeRobot v3 payload-graph validation, and format-only v3-to-v2.1 conversion; robot runtimes own schemas, task policy, and provenance |

### Ownership Boundary

`embodied-ops` owns cross-robot **operational mechanics, observation contracts,
coordination leases, and skill/MCP transport**. Robot repositories still own
**physical actuator authority**, drivers (CAN/serial/ROS), unit conversion,
kinematics/IK/collision planners, hardware safety relays, camera drivers & JPEG
encoding, model weights, and deployment profiles. See
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full ownership matrix
and explicit non-goals.

---

## Runtime, Camera Preview & Guarded Skills (`v0.14`)

### Multi-arm snapshots & camera preview

```python
from embodied_ops.runtime import (
    ArmSample,
    ArmSpec,
    CameraPreviewHttpServer,
    HttpCameraReader,
    RobotSnapshot,
)

# Any CameraReader (e.g., OpenArm CameraPreviewServer, A1 CameraWebPreview / DirectCameraService)
# can be served over stdlib HTTP (/healthz, /{role}.mjpg, /snapshot/{role}.jpg) with
# X-Frame-Seq and X-Frame-Age-Ms headers, and consumed read-only without reopening hardware:
preview_server = CameraPreviewHttpServer(reader, host="127.0.0.1", port=8765)
url = preview_server.start()
remote_reader = HttpCameraReader(url, roles=("front", "wrist"), role_aliases={"front": "agent"})
frame = remote_reader.latest_jpeg("front")
```

### Unified HTTP & MCP skills

```python
from embodied_ops.skills import (
    SkillExecutionGate,
    SkillHttpServer,
    SkillMcpBridge,
    SkillRegistry,
    SkillSpec,
)

gate = SkillExecutionGate()
registry = SkillRegistry(robot_id="example-arm", gate=gate)
registry.register(
    SkillSpec(name="get_state", description="Read robot state", access="read"),
    lambda _args, _ctx: {"ok": True},
)
registry.register(
    SkillSpec(name="stop", description="Cancel active motion", access="control"),
    lambda _args, _ctx: {"ok": True, **gate.cancel_active().to_dict()},
)

server = SkillHttpServer(registry, host="127.0.0.1", port=8780, camera_reader=remote_reader)
base_url = server.start()  # Serves /healthz, /api/skills/{catalog,invoke,stop}, /api/camera/{role}.jpg

bridge = SkillMcpBridge(skill_url=base_url)  # Exposes robot_* MCP tools over stdio
bridge.serve_stdio()
```

### Ownership-safe inference leases

```python
from embodied_ops.inference import (
    GraspGenHttpClient,
    InferenceEndpoint,
    ManagedInferenceLease,
    ManagedResource,
)

lease = ManagedInferenceLease(
    endpoint=InferenceEndpoint(url="http://127.0.0.1:8890", protocol="http", model_id="graspgen"),
    resources=[
        ManagedResource.from_lifecycle(
            "gpu-worker", is_alive=check_worker, start=start_worker, stop=stop_worker
        ),
        ManagedResource.from_lifecycle(
            "ssh-tunnel", is_alive=check_tunnel, start=start_tunnel, stop=stop_tunnel
        ),
    ],
)
with lease as endpoint:
    client = GraspGenHttpClient(endpoint.url)
    grasps = client.infer_from_depth_b64(
        depth_mm_b64=..., height=480, width=640, fx=..., fy=..., cx=..., cy=...
    )
# Already-running ("borrowed") resources stay alive; only newly started ("owned") resources stop.
```

---

## Unified Web Workspace (`embodied-ops[web]`)

A robot repository implements `PanelAdapter` (for supervised workflows) and attaches only the capabilities it supports (`WorkflowProvider`, `TelemetryProvider`, `CameraStreamProvider`, `TaskLibraryProvider`, `TwinProvider`, `SkillProxy`, optional `PasswordCookieAuth`). The unified `aiohttp` shell and packaged React 19 UI drive tabs dynamically from `GET /api/capabilities`:

```python
from embodied_ops.operator_panel import OperatorPanelApplication
from embodied_ops.workspace import (
    LocalWorkflowProvider,
    WorkspaceCapabilities,
    WorkspaceConfig,
    run_workspace,
)

app = OperatorPanelApplication(adapter)
run_workspace(
    WorkspaceConfig(
        capabilities=WorkspaceCapabilities(robot_id="openarm", title="OpenArm"),
        bind="127.0.0.1",
        port=8766,
    ),
    workflow=LocalWorkflowProvider(app),
)
```

`GET /api/status` returns a versioned, read-only workflow snapshot (`run_id`,
`revision`, `input_revision`, lifecycle state, typed progress, and currently
accepted guarded-input actions). See
[`src/embodied_ops/operator_panel/README.md`](src/embodied_ops/operator_panel/README.md)
for adapter contracts, and [`docs/source-calibration.md`](docs/source-calibration.md)
for teleoperation source calibration provenance.

## Atomic Artifacts & Evaluation Plans

```python
from pathlib import Path
from embodied_ops import EvaluationPlan, OutputDirectoryTransaction

with OutputDirectoryTransaction(Path("runs/eval-001")) as tx:
    assert tx.path is not None
    (tx.path / "metrics.json").write_text("{}\n")
    tx.commit()

plan = EvaluationPlan(
    identifier="fruit-placement",
    task_ids=("apple_bowl", "mango_plate"),
    attempts_per_task=3,
)
for slot in plan.slots():
    print(slot.sequence, slot.total, slot.task_id)
```

## Development

```bash
uv sync --all-extras --dev
uv run --all-extras pytest -q
uv run ruff check .
uv run ruff format --check .
```
