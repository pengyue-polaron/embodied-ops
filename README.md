<h1 align="center">embodied-ops</h1>

<p align="center">
  Hardware-independent operational core and runtime design standard for embodied AI systems.
</p>

<p align="center">
  <a href="LICENSE"><img alt="Apache-2.0 License" src="https://img.shields.io/badge/License-Apache--2.0-blue.svg"></a>
</p>

`embodied-ops` is the shared operational foundation behind **OpenArm Runtime**, **Galaxea A1 Runtime**, and **Unitree G1 Runtime**. It packages the workflows, interfaces, and runtime contracts that stay the same across robots so each hardware repository can stay thin and focused on physical control. The core package uses only the Python standard library with zero mandatory runtime dependencies.

## Design Philosophy

Embodied AI experiments share a surprisingly uniform lifecycle regardless of robot morphology. Teams collect demonstrations, curate and export datasets, run policies or grasp models, monitor cameras and joint telemetry, and expose safe skills to operators and AI agents. Every time a new arm or humanoid joins the lab, rebuilding the web console, dataset queue, camera preview server, or MCP bridge from scratch creates drift and maintenance overhead.

`embodied-ops` separates the problem cleanly into two halves:

1. **Physical authority belongs to the Runtime.** Each robot runtime owns its real-time motor control loop, hardware drivers, kinematics, inverse kinematics, collision boundaries, calibration, and physical safety limits.
2. **Operational workflows and interaction belong to `embodied-ops`.** Everything above the actuator boundary lives here: the unified Web Workspace and 3D viewer shell, camera preview transport, guarded skill execution and MCP stdio bridge, LeRobot dataset recording and background export, inference leases, and lightweight GraspGen pose primitives.

We follow five guiding principles across `embodied-ops` and every runtime built on top of it:

- **Plain, minimal abstractions.** The cleanest abstraction is always the simplest one. Share real mechanics that repeat across robots, and never force unrelated hardware morphologies into an awkward common denominator.
- **Unified operator semantics.** Every robot speaks the same operational language. Standard lifecycle actions such as **Ready**, **Park**, and **Reset** keep consistent names and expectations across platforms, while each runtime implements the exact physical posture and trajectory suited to its own mechanics.
- **Avoid ROS by default.** Heavy middleware stacks coupled to specific Ubuntu releases slow down iteration and introduce fragile environment dependencies. Modern runtimes communicate directly with hardware over native C++, CAN, USB, or lightweight DDS and expose clean HTTP and MCP interfaces for humans and agents.
- **Beat official baselines.** Vendor SDK examples and factory controllers are rarely optimal for real-world manipulation. Every runtime is expected to measure, calibrate, and tune its control loop, kinematics, and teleoperation ergonomics until it clearly outperforms the official baseline.
- **No defensive over-engineering.** Write direct, readable code that solves real hardware and operational failures. Avoid speculative guard layers, bloated compatibility shims, and redundant abstraction towers.

For the full engineering checklist when building or auditing a robot runtime, read [`docs/RUNTIME_STANDARD.md`](docs/RUNTIME_STANDARD.md).

## Unified Web Workspace

Every runtime built on `embodied-ops[web]` shares the same browser interface, automatically adapting its tabs, 3D model, and camera grid from `GET /api/capabilities`, and its joint signal groups from `GET /api/signals`. Below is the same packaged UI running across **Galaxea A1**, **OpenArm**, and **Unitree G1**.

<p align="center">
  <img src="docs/assets/workspace_collection.webp" alt="Unified Web Workspace collection view with live Galaxea A1 agent and wrist cameras" width="98%">
</p>

<p align="center">
  <img src="docs/assets/workspace_3d_twin.webp" alt="Unified Web Workspace 3D digital twin and interactive IK planner on bimanual OpenArm" width="98%">
</p>

<p align="center">
  <img src="docs/assets/workspace_signals.webp" alt="Unified Web Workspace named-group joint signals and diagnostics on Unitree G1" width="98%">
</p>

## Supported Robot Runtimes

| Runtime | Hardware | Real-Time Stack | Shared `embodied-ops` Surface |
| --- | --- | --- | --- |
| **OpenArm Runtime** | Bimanual 7-DoF OpenArm arms with wrist and workspace RealSense cameras | Native C++ SocketCAN loop | Web Workspace, 3D GLB twin, Camera Preview, Guarded Skills and MCP, LeRobot export, GraspGen |
| **Galaxea A1 Runtime** | Single-arm 6-DoF Galaxea A1 with SO leader and dual cameras | Native C++ USB-CDC loop | Web Workspace, 3D GLB twin, Camera Preview, Guarded Skills and MCP, Inference Framing, LeRobot export |
| **Unitree G1 Runtime** | Dual-arm Unitree G1 humanoid with Dex3-1 dexterous hands | Native CycloneDDS and low-latency arm controller | Web Workspace, 3D GLB twin, Grouped Arm and Hand Signals, Guarded Skills and MCP, Teleop Clutch |

## Shared Capabilities

| Area | Package | What It Provides |
| --- | --- | --- |
| Unified Web Workspace | `embodied_ops.workspace` | Shared `aiohttp` shell, packaged React and Three.js UI, dynamic robot favicon, skill and MJPEG proxies, HTTP health probes, and generic named-group `SignalRingBuffer` |
| Guarded Skills and MCP | `embodied_ops.skills` | Single-source `SkillRegistry`, exclusive `SkillExecutionGate` with cancellation epochs, stdlib `SkillHttpServer`, and `SkillMcpBridge` with `run_skill_mcp_stdio` |
| Runtime Contracts | `embodied_ops.runtime` | `ArmSpec`, `ArmSample`, `JointGroupSpec`, `JointGroupSample`, `RobotSnapshot`, `ThreadedCameraPreviewServer`, `CameraPreviewHttpServer`, and `HttpCameraReader` |
| Inference and GraspGen | `embodied_ops.inference` | `InferenceEndpoint`, ownership-safe `ManagedInferenceLease`, `GraspGenHttpClient`, and pure-stdlib `GraspCandidate` transform, pre-grasp, and ranking primitives |
| Collection and Datasets | `embodied_ops.collection`, `embodied_ops.datasets`, `embodied_ops.export_queue` | Interactive capture protocol, leading-stillness trimming, `AtomicLeRobotEpisode` atomic staging and commit, `IdleExportWorker`, and LeRobot v3 to v2.1 conversion |
| Operator Panel and Tasks | `embodied_ops.operator_panel`, `embodied_ops.task_registry`, `embodied_ops.evaluation` | Standardized workflow and posture form builders, process supervision, create-only task prompt registries, and deterministic evaluation plans |
| Teleoperation Primitives | `embodied_ops.teleop` | Source-neutral Cartesian targets, `CartesianClutchMapper`, `CartesianTargetGuard`, and optional ZeroMQ transport |

## Installation

Install the zero-dependency core or enable only the extras your runtime needs:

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

A runtime MCP entrypoint reduces to a single call:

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
raw = client.infer_from_depth_b64(depth_mm_b64=..., height=480, width=640, fx=..., fy=..., cx=..., cy=...)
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

## Documentation

- [`docs/RUNTIME_STANDARD.md`](docs/RUNTIME_STANDARD.md): Design standard for building and documenting robot runtimes
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): Ownership matrix and explicit non-goals
- [`src/embodied_ops/operator_panel/README.md`](src/embodied_ops/operator_panel/README.md): Panel adapter contract
- [`docs/source-calibration.md`](docs/source-calibration.md): Teleoperation source calibration provenance

## Development

```bash
uv sync --all-extras --dev
uv run ruff check src/
npm --prefix web ci && npm --prefix web run build
```
