<h1 align="center">embodied-ops</h1>

<p align="center">
  One workspace for robot teleoperation, data collection, and policy evaluation.
</p>

<p align="center">
  <a href="https://pypi.org/project/embodied-ops/"><img alt="PyPI" src="https://img.shields.io/pypi/v/embodied-ops?style=flat-square&logo=pypi&logoColor=white&color=2E5F8A"></a>
  <a href="https://pypi.org/project/embodied-ops/"><img alt="Python Versions" src="https://img.shields.io/pypi/pyversions/embodied-ops?style=flat-square&logo=python&logoColor=white&color=334155"></a>
  <a href="docs/RUNTIME_STANDARD.md"><img alt="Runtime Standard" src="https://img.shields.io/badge/Docs-Runtime_Standard-0F766E?style=flat-square&logo=readthedocs&logoColor=white"></a>
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/License-Apache--2.0-475569?style=flat-square"></a>
</p>

<p align="center">
  <img src="docs/assets/architecture_overview.svg" alt="Browser, HTTP, MCP and CLI clients share embodied-ops workflows across OpenArm, Galaxea A1 and Unitree G1 runtimes" width="100%">
</p>

Each robot runs its own control loop. `embodied-ops` gives all three the same tools to preview cameras, record demonstrations, export LeRobot datasets, and run guarded skills. The core uses only the Python standard library.

## Supported Robot Runtimes

<table>
  <tr>
    <td width="33.3%" align="center" valign="top">
      <a href="https://github.com/pengyue-polaron/openarm-runtime">
        <img src="docs/assets/robots/openarm_thumb.webp" alt="OpenArm Runtime bimanual station" width="100%">
      </a>
      <br>
      <strong><a href="https://github.com/pengyue-polaron/openarm-runtime">OpenArm Runtime</a></strong>
      <br>
      <sub>Two 7-DoF arms with wrist force sensing</sub>
    </td>
    <td width="33.3%" align="center" valign="top">
      <a href="https://github.com/pengyue-polaron/galaxea-a1-runtime">
        <img src="docs/assets/robots/galaxea_a1_thumb.webp" alt="Galaxea A1 follower and SO-101 leader station" width="100%">
      </a>
      <br>
      <strong><a href="https://github.com/pengyue-polaron/galaxea-a1-runtime">Galaxea A1 Runtime</a></strong>
      <br>
      <sub>6-DoF arm with an SO-101 leader</sub>
    </td>
    <td width="33.3%" align="center" valign="top">
      <a href="https://github.com/pengyue-polaron/unitree-g1-runtime">
        <img src="docs/assets/robots/unitree_g1_thumb.webp" alt="Unitree G1 model with both Dex3-1 hands extended" width="100%">
      </a>
      <br>
      <strong><a href="https://github.com/pengyue-polaron/unitree-g1-runtime">Unitree G1 Runtime</a></strong>
      <br>
      <sub>G1-29 with Dex3-1 hands and XR tracking</sub>
    </td>
  </tr>
</table>

## Design Philosophy

**Ready**, **Park**, and **Reset** have the same meaning across stations. The motion behind each command depends on the robot. For example, the workspace can request **Ready**, but only the runtime knows how to move its arms into the working pose.

- **The runtime controls the hardware.** It owns drivers, calibration, kinematics, collision checks, and physical limits.
- **`embodied-ops` coordinates the work.** It serves the browser workspace, routes skill requests, manages inference leases, and queues dataset exports.

We share code when a workflow repeats across robots. Each runtime keeps its native hardware interface where possible, adds checks for observed failure modes, and measures control changes against the vendor baseline. The [architecture guide](docs/ARCHITECTURE.md) lists which layer owns each operation.

> [!NOTE]
> Building or auditing a new robot runtime? Read the complete engineering checklist in [`docs/RUNTIME_STANDARD.md`](docs/RUNTIME_STANDARD.md).

## Unified Web Workspace

Every runtime built on `embodied-ops[web]` runs the exact same packaged browser interface, dynamically adapting its features, 3D robot model, and camera grid from `GET /api/capabilities`, its operator workflows from `GET /api/catalog`, and its live telemetry groups from `GET /api/signals`.

<p align="center">
  <img src="docs/assets/workspace_collection.webp" alt="Unified Web Workspace collection view with live Galaxea A1 front and wrist cameras" width="96%">
  <br>
  <em>Live demonstration collection and task management on Galaxea A1 with synchronized front and wrist camera feeds.</em>
</p>

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="docs/assets/workspace_3d_twin.webp" alt="Unified Web Workspace 3D digital twin and interactive IK planner on bimanual OpenArm" width="100%">
      <br>
      <sub><strong>3D Digital Twin & Interactive IK</strong> · Real-time Three.js GLB viewer on bimanual OpenArm.</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="docs/assets/workspace_signals.webp" alt="Unified Web Workspace named-group joint signals and diagnostics on Unitree G1" width="100%">
      <br>
      <sub><strong>Named-Group Joint Signals</strong> · Four-group arm and Dex3-1 hand telemetry on Unitree G1.</sub>
    </td>
  </tr>
</table>

## Shared Capabilities

| Area | Module | What It Provides |
| --- | --- | --- |
| Unified Web Workspace | `embodied_ops.workspace` | Shared `aiohttp` shell, packaged React and Three.js UI, dynamic robot favicon, skill and MJPEG proxies, HTTP health probes, and generic named-group `SignalRingBuffer` |
| Guarded Skills and MCP | `embodied_ops.skills` | Single-source `SkillRegistry`, exclusive `SkillExecutionGate` with cancellation epochs, stdlib `SkillHttpServer`, and `SkillMcpBridge` with `run_skill_mcp_stdio` |
| Runtime Contracts | `embodied_ops.runtime` | `ArmSpec`, `ArmSample`, `JointGroupSpec`, `JointGroupSample`, `RobotSnapshot`, `ThreadedCameraPreviewServer`, `CameraPreviewHttpServer`, and `HttpCameraReader` |
| Inference and GraspGen | `embodied_ops.inference` | `InferenceEndpoint`, ownership-safe `ManagedInferenceLease`, `GraspGenHttpClient`, and pure-stdlib `GraspCandidate` transform, pre-grasp, and ranking primitives |
| Collection and Datasets | `embodied_ops.collection`, `datasets`, `export_queue` | Interactive capture protocol, leading-stillness trimming, `AtomicLeRobotEpisode` staging and commit, `IdleExportWorker`, and LeRobot v3 to v2.1 conversion |
| Operator Panel and Tasks | `embodied_ops.operator_panel`, `task_registry`, `evaluation` | Standardized workflow and posture form builders, process supervision, create-only task prompt registries, and deterministic evaluation plans |
| Teleoperation Primitives | `embodied_ops.teleop` | Source-neutral Cartesian targets, `CartesianClutchMapper`, `CartesianTargetGuard`, and optional ZeroMQ transport |

## Installation

Install the zero-dependency core or add only the optional extras your runtime uses:

```bash
python -m pip install embodied-ops

# Unified Web Workspace server and React UI
python -m pip install "embodied-ops[web]"

# LeRobot v3 atomic dataset writer and v2.1 exporter
python -m pip install "embodied-ops[lerobot-dataset]"

# Hugging Face artifact publishing and retrieval
python -m pip install "embodied-ops[huggingface]"

# ZeroMQ Cartesian teleoperation transport
python -m pip install "embodied-ops[teleop-zmq]"
```

## Quick Start

### Launch a Unified Web Workspace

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

<details>
<summary><strong>More Examples: Guarded HTTP &amp; MCP Skills and GraspGen SE(3) Ranking</strong></summary>

### Expose Guarded Skills over HTTP and MCP

```python
from embodied_ops.skills import (
    SkillExecutionGate,
    SkillHttpServer,
    SkillRegistry,
    SkillSpec,
    run_skill_mcp_stdio,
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

server = SkillHttpServer(registry, host="127.0.0.1", port=8780)
server.serve_forever()
```

```python
from embodied_ops.skills import run_skill_mcp_stdio

raise SystemExit(
    run_skill_mcp_stdio(
        default_url="http://127.0.0.1:8780",
        server_name="example-arm-skills",
    )
)
```

### Transform and Rank GraspGen Candidates

```python
from embodied_ops.inference import GraspCandidate, GraspGenHttpClient, filter_and_rank_grasps

client = GraspGenHttpClient("http://127.0.0.1:8890")
raw = client.infer_from_depth_b64(
    depth_mm_b64=..., height=480, width=640, fx=..., fy=..., cx=..., cy=...
)
candidates = [
    GraspCandidate(
        position_m=tuple(item["position"]),
        quat_wxyz=tuple(item["quat_wxyz"]),
        score=item["score"],
        width_m=item.get("width_m"),
        frame=item.get("frame", "camera"),
    ).transformed(t_base_cam, frame="base")
    for item in raw["candidates"]
]
best = filter_and_rank_grasps(candidates, min_score=0.5, max_results=5)
```

</details>

## Documentation and Development

- [`docs/RUNTIME_STANDARD.md`](docs/RUNTIME_STANDARD.md): Design standard for building and auditing robot runtimes
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): Ownership matrix and explicit non-goals
- [`src/embodied_ops/operator_panel/README.md`](src/embodied_ops/operator_panel/README.md): Panel adapter contract
- [`docs/source-calibration.md`](docs/source-calibration.md): Teleoperation source calibration provenance

```bash
uv sync --all-extras --dev
uv run ruff check src/
npm --prefix web ci && npm --prefix web run build
```
