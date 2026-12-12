# Runtime Design Standard

This document defines the shared engineering context for every robot runtime built on top of `embodied-ops`. Humans and AI agents creating or maintaining a runtime repository should follow these standards so every robot feels consistent to operate while remaining fast, simple, and true to its hardware.

## 1. Thin Runtimes, Shared Operational Core

A robot runtime owns the physical machine. It should never re-implement generic operational infrastructure that already lives in `embodied-ops`.

| Owned by the Robot Runtime | Delegated to `embodied-ops` |
| --- | --- |
| Real-time control loops, motor drivers, CAN/USB/DDS I/O | Web Workspace HTTP shell and React/Three.js UI |
| URDF, forward and inverse kinematics, collision checking | Camera preview HTTP transport and MJPEG proxy |
| Calibration, gravity compensation, joint limits, e-stop | Guarded skill registry, execution gate, HTTP server, and MCP stdio bridge |
| Camera SDK drivers and sensor calibration | LeRobot v3 atomic episode writer, background export queue, and v2.1 conversion |
| Model deployment profiles and policy wrappers | Inference endpoint leases, `GraspGenHttpClient`, and GraspGen SE(3) pose primitives |

Keep every Python runtime repository in a clean `src/<package_name>/` layout with `pyproject.toml` and `uv.lock`, pinned to the current `embodied-ops` minor release.

## 2. Avoid ROS by Default

Prefer direct, native hardware interfaces over ROS or ROS 2 whenever the hardware protocol allows it.

- ROS couples a robot workstation to a single Ubuntu release, slows cold starts, and complicates packaging across heterogeneous hosts such as Jetson, x86 workstations, and GPU servers.
- Direct C++17 or native protocol loops over SocketCAN, USB-CDC, or CycloneDDS deliver lower latency, deterministic timing, and single-command installs with `uv`.
- For human operators and AI agents, expose clean HTTP endpoints, MJPEG previews, and MCP tools rather than requiring a ROS graph on the client side.

## 3. Beat Official Baselines

Official vendor demos and SDK controllers are a starting point, not the finish line. Every runtime should measure real hardware behavior, identify bottlenecks in official software, and document the concrete engineering improvements made:

- Replace sluggish vendor polling loops with tuned high-frequency control loops and calibrated gravity or impedance compensation.
- Fix kinematic frame errors, joint-limit mismatches, or camera framing discrepancies rather than hiding them in downstream training.
- Present clear before-and-after comparisons in the runtime README, using clean benchmark plots or paper-style figures whenever quantitative measurements are available.

## 4. Uniform Posture Semantics

Different robots rest and work in different physical geometries, yet operators and agents expect the same three posture primitives everywhere:

- **Ready**: Move smoothly into the active working posture where teleoperation, grasping, or policy rollout begins. For bimanual arms and humanoids this is typically a raised forward workspace pose; for tabletop arms it is the neutral operating pose above the table.
- **Park**: Move smoothly into the safe resting posture before releasing torque or powering down. For vertical arms and humanoids this is typically a relaxed hanging posture; for tabletop arms it is a compact folded home pose.
- **Reset**: Return to the tracked collection or evaluation start state between episodes, ensuring consistent initial conditions across demonstrations and rollouts.

Expose these postures with consistent names across CLI commands, Operator Panel workflows, and MCP skills, while keeping each robot's exact waypoints, velocity limits, and collision guards inside its own runtime.

## 5. Clean Signal and Sensor Reporting

Do not force multi-DOF hardware into legacy single-arm schemas.

- Use `SignalRingBuffer` and named joint groups in `GET /api/signals` so arms, grippers, torsos, and dexterous hands each report their true joint names and units natively.
- Declare cameras declaratively through `WorkspaceCapabilities.cameras` so the Web Workspace and inference framing tabs adapt automatically to any camera topology.
- Share `probe_skill_server` and `run_skill_mcp_stdio` rather than duplicating boilerplate HTTP probes or stdio loops across repositories.

## 6. No Defensive Over-Engineering

Keep runtime code direct, legible, and proportional to real failure modes:

- Protect real physical boundaries such as joint limits, freshness checks, workspace clearance, and exclusive motion leases.
- Do not build speculative compatibility shims, redundant schema-version layers, ceremonial abstraction hierarchies, or unnecessary test frameworks for code that changes rapidly alongside hardware.
- When removing obsolete stacks or legacy filenames, delete them cleanly instead of keeping parallel legacy paths alive.

## 7. Unified README Structure and Writing Style

Every runtime repository README should follow the same five-section flow so readers can move between robots effortlessly:

1. **Overview**: What the repository is, which robot it controls, and how it fits into the `embodied-ops` ecosystem.
2. **Hardware Setup**: Clear description of the physical robot, sensors, host compute, and visual setup photos or renders.
3. **Core Capabilities**: Teleoperation, data collection, policy inference, guarded agent skills, and Web Workspace operation.
4. **Optimizations Over the Official Stack**: Concrete improvements over vendor baselines with clean visual comparisons or paper-style figures.
5. **Research, Dependencies, and Quick Start**: Papers or projects built on this runtime when applicable, exact dependency relationship with `embodied-ops`, and concise setup and launch commands.

Write documentation in clear, natural prose. Avoid dumping dense strings of numbers in narrative paragraphs, avoid cluttering sentences with stacked parentheses, and avoid chaining em-dashes. Let tables, code blocks, and figures carry structured data while the text stays easy to read.

## 8. GraspGen-X skill contract

Use `observe_scene(for_grasp=true)` → `plan_grasp` → `execute_grasp`. Register the shared specs and parsers from `embodied_ops.skills`.

| Skill | Access | Contract |
| --- | --- | --- |
| `observe_scene(for_grasp=true)` | read | Return an opaque `frame_id` and `image_jpeg_b64`. MCP sends the JPEG as image content alongside JSON metadata. |
| `plan_grasp(frame_id, bbox_xyxy)` | read | Check feasibility and return a `plan_id` without motion. Only multi-arm runtimes advertise an optional `side`. |
| `execute_grasp(plan_id)` | mutate | Execute the stored plan through the motion gate. Report `grasp_held` as `true` for confirmed hold, `false` for confirmed empty, or `null` when unknown. |
| `grasp_infer(frame_id, bbox_xyxy, topk=24)` | read, optional | Return ranked grasp candidates for inspection. |
| `grasp_health()` | read, optional | Return `ok`, `ready`, `model`, `gripper`, and `backend`. |

`bbox_xyxy` is a nonempty rectangle `[x0, y0, x1, y1]` in integer pixel coordinates of the original JPEG. The origin is top left, x increases rightward and y downward. The box includes pixels with `x0 <= x < x1` and `y0 <= y < y1`. The full image is `[0, 0, width, height]`.

The robot owns the captured RGB-D frames, calibration, coordinate transforms and plans. It checks bounds and freshness and rejects unknown or stale IDs. Clients pass IDs and pixel coordinates. A candidate's `frame` names its coordinate system, distinct from the observation's `frame_id`.

A canonical `GraspCandidate` uses metres and a scalar-first unit quaternion. Both `candidate_id` and `width_m` may be `null`.

```json
{"candidate_id":"g1","position_m":[0.1,0.0,0.5],"quat_wxyz":[1,0,0,0],"score":0.93,"width_m":0.04,"frame":"camera","metadata":{}}
```
