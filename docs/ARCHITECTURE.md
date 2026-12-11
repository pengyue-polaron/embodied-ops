# Architecture

`embodied-ops` is the zero-dependency operational and coordination layer shared
across embodied robot stacks (**OpenArm Runtime** and **Galaxea A1 Runtime**).
It standardizes workflows, runtime observation contracts, guarded skill
execution, and inference lifecycle mechanics that share the exact same semantics
across robots — without becoming a monolithic robot framework.

## Ownership Matrix

| Layer | `embodied-ops` owns | Robot Runtime owns |
| --- | --- | --- |
| Runtime observation & coordination (`embodied_ops.runtime`) | Multi-arm `ArmSpec` / `ArmSample` / `RobotSnapshot` (radians, per-arm `seq` & `monotonic_s`, freshness & pair-skew checks), `validate_finite_vector`, `CameraFrame` / `CameraReader` / `FreshCameraReader` (`camera.py`), stdlib `CameraPreviewHttpServer` & strict `HttpCameraReader` (`camera_http.py`), and fail-closed `SessionLeaseManager` (multi-observer, exclusive command lease, independent heartbeat & command-inactivity watchdogs) | Hardware drivers (CAN/serial/ROS), unit conversion, physical actuator authority, motor enable/disable, calibration, physical safety relays, joint-limit policy (clamp vs reject), and reset |
| Guarded skills & MCP (`embodied_ops.skills`) | Single-source `SkillRegistry`, atomic `SkillExecutionGate` (`CancellationToken`, `stop_generation` epochs, `run_exclusive()`), stdlib `SkillHttpServer` + `run_skill_http_server` (`/healthz`, `/api/skills/{catalog,invoke,stop}`, `/api/camera/{role}.jpg`, plus robot-owned `RouteBinding`s), and bounded-pool `SkillMcpBridge` with dedicated stop fast-path | Planners, IK solvers (e.g., `mink` QP-IK on OpenArm, `FastLmIkSolver` / `TRAC-IK` on A1), collision models, trajectory parameterization/pacing, perception/grasp transforms, and hardware execution |
| Inference lifecycle (`embodied_ops.inference`) | `InferenceEndpoint`, `InferenceProvider` / `ExternalEndpointProvider`, ownership-safe `ManagedInferenceLease` (independent resource rollback, borrowed-resource preservation, primary-exception preservation), `JointActionContract`, and strict stdlib `GraspGenHttpClient` | Model weights, SSH/systemd deployment profiles, policy wire transports (e.g., OpenPI WebSocket/MessagePack, OAP1), preprocessing, and action scaling |
| Operator workflow & Panel (`embodied_ops.operator_panel`, `console`, `collection`, `task_registry`, `evaluation`) | CLI levels, check/dataset presentation, collection interaction & summaries, task catalogs, deterministic evaluation plans, versioned Panel schemas, run-scoped terminal/button input gates, and exclusive owned-process supervision | Available commands, readiness gates, workflow composition, Web 3D digital twin / Viser dashboards, and hardware decisions |
| Foxglove presentation (`embodied_ops.foxglove`) | Robot-neutral Collection Console, strict per-layout topic/service state, and organization-layout API mechanics | Native messages/services, bridge lifecycle, concrete layout, URDF/sensors, network policy, and action authorization |
| Artifacts (`embodied_ops.artifacts`, `artifact_store`) | Atomic directory/file publication, manifests & SHA-256 digests, verified provider retrieval, and pinned code environments | Artifact identity, model policy, credentials, and retention |
| Cartesian teleoperation (`embodied_ops.teleop`) | Source-neutral target/status/feedback/command/episode schemas, latest-state ZMQ PUB/SUB, idempotent commands, `CartesianClutchMapper`, `CartesianTargetGuard`, and atomic episode manifests | Device protocol, calibration, thresholds, native action conversion, workspace/physical safety policy, cameras, and retention |
| Dataset interoperability (`embodied_ops.datasets.lerobot`) | LeRobot v3 payload-graph validation and format-only v3-to-v2.1 conversion proven by OpenArm Runtime and Galaxea A1 Runtime | Robot feature schema, task policy, provenance, collection, and derivative configuration |
| Hardware | **Nothing** | Drivers, SocketCAN/serial/ROS, physical safety limits, emergency stops, calibration, and reset |

Optional integrations (`huggingface`, `lerobot-dataset`, `teleop-zmq`,
`teleop-foxglove`) are strictly isolated behind extras so importing the core
package (`embodied_ops`, `embodied_ops.runtime`, `embodied_ops.skills`,
`embodied_ops.inference`) remains 100% pure Python stdlib.

---

## Key Semantic Invariants

### Coordination leases vs. physical actuator authority
`SessionLeaseManager` in `embodied_ops.runtime` standardizes **session-level
coordination**: allowing multiple read-only observers, at most one exclusive
command holder, strict monotonic command sequence & timestamps, deferred release
while a dispatch is in flight, and fail-closed latching on uncertain release
callbacks. It never talks to motors or overrides hardware safety: the robot
runtime remains solely responsible for actuator enablement, relay interlocks,
torque/velocity limits, and physical fault handling.

### Camera preview & cross-clock freshness
`CameraPreviewHttpServer` serves cached JPEG frames from any `CameraReader` on:
- `GET /healthz` (and `/health`): by default (when no custom `health_provider`
  is supplied), returns HTTP `200` when all configured streams are ready,
  fresh, and error-free; HTTP `503` otherwise.
- `GET /snapshot/{role}.jpg`: latest cached JPEG with `X-Frame-Seq` and
  `X-Frame-Age-Ms` response headers (invalid future-dated frames are rejected
  with HTTP `503`).
- `GET /{role}.mjpg`: deduplicated, FPS-throttled `multipart/x-mixed-replace`.

`HttpCameraReader` consumes `/snapshot/{role}.jpg` without opening hardware
devices, requires `X-Frame-Age-Ms` by default (`allow_missing_age_header=False`),
and reconstructs a conservative local timestamp
`monotonic_s = t_request_start - (X-Frame-Age-Ms / 1000)` so freshness checks
stay valid across both localhost and LAN hops without sharing OS clock domains.
Wrap any reader with `FreshCameraReader(reader, max_age_s=...)` to enforce
robot-specific age bounds uniformly across skills and snapshots.

### Canonical Skill HTTP & MCP surface
Every robot using `SkillHttpServer` exposes the exact same discovery, health,
invocation, and cancellation contract:
- `GET /healthz` (and `/health`)
- `GET /api/skills/catalog` — single source of truth for MCP tool schemas and
  current `stop_generation`
- `POST /api/skills/invoke` — dispatches any registered skill (supporting
  `expected_stop_generation` to reject mutations queued before a stop)
- `POST /api/skills/stop` — stop fast-path that immediately trips the active
  `CancellationToken` and increments `stop_generation` without waiting for the
  active skill to unwind (while running its fast synchronous stop hook)
- `GET /api/camera/{role}.jpg` — built-in JPEG snapshot route whenever a
  `camera_reader` is attached

Robots may bind legacy/ergonomic routes (e.g., `/api/state`, `/api/scene`,
`/api/skill/*`) via `RouteBinding` onto the same `SkillRegistry`. While
transport and discovery are identical across robots, **skill argument payloads
remain robot-specific** (e.g., OpenArm requires `side` + 7 joints; Galaxea A1
uses a single 6-DOF arm).

---

## Explicit Non-Goals (What Stays Out of `embodied-ops`)

To prevent leaky abstractions and dependency bloat, the following intentionally
remain in each robot runtime repository:
- Camera capture drivers, V4L2/RealSense SDKs, OpenCV/JPEG encoding, and
  zero-copy raw RGB-D IPC sockets
- Robot backends, URDF/MJCF models, IK solvers, collision checkers, and
  trajectory planners/pacers
- Actuator limits, hardware relays, CAN/serial/ROS 1/ROS 2 transport code, and
  C++ real-time controllers
- Robot-specific web dashboards (OpenArm MuJoCo 3D twin, Galaxea A1 Viser)
- SSH/systemd GPU worker deployment profiles and NumPy/MessagePack policy wire
  clients

---

## Dependency Direction

```text
embodied-ops (pure stdlib core + optional extras)
  -> robot-specific adapters (runtime/skills/inference/panel/datasets)
  -> robot Runtime, planners, safety relays, and hardware owners (C++ / ROS / CAN)
```

Dependencies must never point upward from hardware or transport layers into
application collection modules merely to reuse a helper type.
