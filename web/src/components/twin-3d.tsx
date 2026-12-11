import { useEffect, useRef, useState } from "react"
import * as THREE from "three"
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js"
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js"
import { Crosshair, Play, RotateCcw } from "lucide-react"
import { FormMessage, Status, type Confirm } from "@/components/feedback"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { json, useCommand } from "@/lib/api"
import type { Telemetry, TwinArmState, TwinState, WorkspaceCapabilities } from "@/lib/contracts"

type ClearanceInfo = {
  collision: boolean
  reason?: string
  min_desk_clearance_mm?: number | null
  min_self_clearance_mm?: number | null
}

type IkResult = {
  ok: boolean
  converged: boolean
  arm: string
  q_rad: number[]
  tcp: { position: number[]; quat_wxyz: number[] }
  pos_err_mm: number
  rot_err_deg: number
  clearance?: ClearanceInfo
  link_poses?: Record<string, number[]>
}

type FkResult = {
  ok: boolean
  arms?: Record<string, { tcp: { position: number[]; quat_wxyz: number[] } }>
  clearance?: ClearanceInfo
  link_poses?: Record<string, number[]>
}

const radToDeg = (r: number) => (r * 180) / Math.PI
const degToRad = (d: number) => (d * Math.PI) / 180

export default function Twin3D({
  capabilities,
  telemetry,
  active,
  confirm,
}: {
  capabilities: WorkspaceCapabilities
  telemetry: Telemetry | null
  active: boolean
  confirm: Confirm
}) {
  const twin: TwinState | undefined = telemetry?.twin
  const arms: Record<string, TwinArmState> = twin?.arms ?? {}
  const armIds = Object.keys(arms)
  const [selectedArm, setSelectedArm] = useState<string>("")
  const armId = armIds.includes(selectedArm) ? selectedArm : (armIds[0] ?? "")
  const activeArm = armId ? arms[armId] : undefined

  const [previewPoses, setPreviewPoses] = useState<Record<string, number[]> | null>(null)
  const [previewQ, setPreviewQ] = useState<number[] | null>(null)
  const [ikInfo, setIkInfo] = useState<IkResult | null>(null)
  const [targetXYZ, setTargetXYZ] = useState<[string, string, string]>(["0.35", "0.00", "0.35"])
  const [initializedFor, setInitializedFor] = useState("")
  const command = useCommand()

  // Initialize XYZ target from the active arm's current TCP once live data arrives or arm switches
  useEffect(() => {
    if (!activeArm || initializedFor === armId) return
    setTargetXYZ([
      activeArm.tcp.position[0].toFixed(3),
      activeArm.tcp.position[1].toFixed(3),
      activeArm.tcp.position[2].toFixed(3),
    ])
    setInitializedFor(armId)
  }, [activeArm, armId, initializedFor])

  const activePoses = previewPoses ?? twin?.link_poses ?? null
  const skillOnline = telemetry?.skill_server?.online === true
  const transforms = telemetry?.transforms ?? []

  function switchArm(next: string) {
    setSelectedArm(next)
    setPreviewPoses(null)
    setPreviewQ(null)
    setIkInfo(null)
    const nextArm = arms[next]
    if (nextArm) {
      setTargetXYZ([
        nextArm.tcp.position[0].toFixed(3),
        nextArm.tcp.position[1].toFixed(3),
        nextArm.tcp.position[2].toFixed(3),
      ])
      setInitializedFor(next)
    }
  }

  function syncFromLive() {
    setPreviewPoses(null)
    setPreviewQ(null)
    setIkInfo(null)
    if (activeArm) {
      setTargetXYZ([
        activeArm.tcp.position[0].toFixed(3),
        activeArm.tcp.position[1].toFixed(3),
        activeArm.tcp.position[2].toFixed(3),
      ])
    }
  }

  function nudge(axis: 0 | 1 | 2, deltaM: number) {
    const base = ikInfo?.tcp.position ?? activeArm?.tcp.position
    if (!base) return
    const next: [number, number, number] = [base[0], base[1], base[2]]
    next[axis] = Number((next[axis] + deltaM).toFixed(4))
    setTargetXYZ([next[0].toFixed(3), next[1].toFixed(3), next[2].toFixed(3)])
    void solveIk(next)
  }

  async function solveIk(posOverride?: [number, number, number]) {
    if (!armId) return
    const pos =
      posOverride ??
      (targetXYZ.map((v) => Number(v)) as [number, number, number])
    if (pos.some((v) => !Number.isFinite(v))) return
    await command.run(async () => {
      const res = await json<IkResult>("/api/ik/solve", {
        values: {
          arm: armId,
          position: pos,
          seed_q_rad: previewQ ?? activeArm?.q_rad,
        },
      })
      setIkInfo(res)
      setPreviewQ(res.q_rad)
      if (res.link_poses) setPreviewPoses(res.link_poses)
    })
  }

  async function jogJoint(index: number, deg: number) {
    if (!activeArm || !armId) return
    const baseQ = [...(previewQ ?? activeArm.q_rad)]
    baseQ[index] = degToRad(deg)
    setPreviewQ(baseQ)
    const armMap: Record<string, number[]> = {}
    for (const [id, state] of Object.entries(arms)) {
      armMap[id] = id === armId ? baseQ : state.q_rad
    }
    try {
      const res = await json<FkResult>("/api/fk/check", {
        values: { arms: armMap },
      })
      if (res.link_poses) setPreviewPoses(res.link_poses)
      const tcp = res.arms?.[armId]?.tcp
      if (tcp) {
        setTargetXYZ([
          tcp.position[0].toFixed(3),
          tcp.position[1].toFixed(3),
          tcp.position[2].toFixed(3),
        ])
      }
    } catch {
      // Keep interactive slider responsive even if a single FK check fails.
    }
  }

  function executePreview() {
    if (!previewQ || !activeArm || !armId) return
    const skillName = activeArm.move_skill || "move_joints"
    const argKey = activeArm.move_arg_key || "q_rad"
    const args: Record<string, unknown> = { [argKey]: previewQ }
    if (activeArm.include_side) {
      args.side = armId
      args.speed_scale = 0.5
    }
    void command.run(async () => {
      if (
        !(await confirm({
          title: `Execute ${activeArm.label} move`,
          description: `Send target joints to ${capabilities.title} Skill Server.`,
          action: "Execute move",
        }))
      )
        return
      await json("/api/skills/invoke", {
        values: { skill: skillName, arguments: args },
        timeoutMs: 25000,
      })
      setPreviewPoses(null)
      setPreviewQ(null)
      setIkInfo(null)
    })
  }

  const displayedQ = previewQ ?? activeArm?.q_rad ?? []
  const jointLabels = activeArm?.joints ?? displayedQ.map((_, i) => `J${i + 1}`)
  const limits = activeArm?.limits_deg
  const hasClearance =
    twin?.collision === true ||
    twin?.min_desk_clearance_mm != null ||
    twin?.min_self_clearance_mm != null

  return (
    <div className="twin-grid">
      <section className="workspace-section twin-viewport-card" aria-label="3D View">
        <header className="section-heading">
          <div className="row">
            <h2>3D View</h2>
            {twin?.available && (
              <span className="meta-pill">
                {previewPoses ? "Preview" : twin.pose_source}
              </span>
            )}
          </div>
          <div className="row">
            {twin?.available && hasClearance ? (
              <Status tone={twin.collision ? "error" : "ok"}>
                {twin.collision
                  ? `Collision · ${twin.reason || "blocked"}`
                  : `Desk ${twin.min_desk_clearance_mm?.toFixed(0) ?? "—"} mm · Self ${twin.min_self_clearance_mm?.toFixed(0) ?? "—"} mm`}
              </Status>
            ) : (
              <Status tone={telemetry?.robot_live ? "ok" : "neutral"}>
                {telemetry?.robot_live ? "Joint feedback live" : "Idle pose"}
              </Status>
            )}
            <Button variant="ghost" size="sm" onClick={syncFromLive}>
              <RotateCcw size={14} />Sync live
            </Button>
          </div>
        </header>
        <GlbViewport
          assetUrl={capabilities.model_asset_url || ""}
          linkPoses={activePoses}
          active={active}
          cameraPosition={twin?.camera_position}
          cameraTarget={twin?.camera_target}
        />
      </section>

      <div className="workspace-column">
        <section className="workspace-section" aria-label="IK target planner">
          <header className="section-heading">
            <h2>IK Planner</h2>
            {armIds.length > 1 && (
              <div className="row">
                {armIds.map((id) => (
                  <Button
                    key={id}
                    variant={armId === id ? "default" : "ghost"}
                    size="sm"
                    onClick={() => switchArm(id)}
                  >
                    {arms[id].label}
                  </Button>
                ))}
              </div>
            )}
          </header>
          <div className="section-body field-form">
            <div className="xyz-grid">
              {(["X (m)", "Y (m)", "Z (m)"] as const).map((label, idx) => (
                <label className="field" key={label}>
                  {label}
                  <Input
                    type="number"
                    step="0.01"
                    value={targetXYZ[idx]}
                    onChange={(e) => {
                      const next = [...targetXYZ] as [string, string, string]
                      next[idx] = e.currentTarget.value
                      setTargetXYZ(next)
                    }}
                  />
                </label>
              ))}
            </div>
            <div className="nudge-row">
              <Button variant="secondary" size="sm" onClick={() => nudge(0, 0.02)}>+X 2cm</Button>
              <Button variant="secondary" size="sm" onClick={() => nudge(0, -0.02)}>-X 2cm</Button>
              <Button variant="secondary" size="sm" onClick={() => nudge(1, 0.02)}>+Y 2cm</Button>
              <Button variant="secondary" size="sm" onClick={() => nudge(1, -0.02)}>-Y 2cm</Button>
              <Button variant="secondary" size="sm" onClick={() => nudge(2, 0.02)}>+Z 2cm</Button>
              <Button variant="secondary" size="sm" onClick={() => nudge(2, -0.02)}>-Z 2cm</Button>
            </div>
            <div className="workflow-actions">
              <Button size="sm" disabled={!activeArm || command.pending} onClick={() => void solveIk()}>
                <Crosshair size={14} />Solve IK
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={!skillOnline || !previewQ || command.pending || ikInfo?.clearance?.collision === true}
                onClick={executePreview}
              >
                <Play size={14} />Execute
              </Button>
            </div>
            {ikInfo && (
              <p className="muted">
                {ikInfo.ok ? "Solution clear" : `Blocked (${ikInfo.clearance?.reason || "infeasible"})`} · pos err{" "}
                {ikInfo.pos_err_mm.toFixed(1)} mm · rot err {ikInfo.rot_err_deg.toFixed(1)}°
              </p>
            )}
            <FormMessage message={command.message} />
          </div>
        </section>

        <section className="workspace-section" aria-label="FK joint jog">
          <header className="section-heading">
            <h2>FK Joint Sliders{armIds.length > 1 && activeArm ? ` (${activeArm.label})` : ""}</h2>
            <span className="muted">deg</span>
          </header>
          <div className="section-body slider-list">
            {displayedQ.map((rad, i) => {
              const deg = radToDeg(rad)
              const lo = limits?.min[i] ?? -180
              const hi = limits?.max[i] ?? 180
              return (
                <label className="joint-slider" key={i}>
                  <span className="joint-slider-label">
                    <strong>{jointLabels[i] ?? `J${i + 1}`}</strong>
                    <code>{deg.toFixed(1)}°</code>
                  </span>
                  <input
                    type="range"
                    min={lo}
                    max={hi}
                    step={0.5}
                    value={deg}
                    onChange={(e) => void jogJoint(i, Number(e.currentTarget.value))}
                  />
                </label>
              )
            })}
          </div>
        </section>

        {transforms.length > 0 && (
          <details className="workspace-section preview-diagnostics">
            <summary>TF frames ({transforms.length})</summary>
            <div className="section-body tf-list">
              {transforms.map(({ parent, child, static: retained, position, quaternion }) => (
                <details key={child} className="tf-item">
                  <summary>
                    {parent} → {child}
                    {retained ? " · static" : ""}
                  </summary>
                  <code>
                    XYZ (m) {position.map((v) => v.toFixed(3)).join(", ")} · Quaternion XYZW{" "}
                    {quaternion.map((v) => v.toFixed(3)).join(", ")}
                  </code>
                </details>
              ))}
            </div>
          </details>
        )}
      </div>
    </div>
  )
}

function applyLinkPoses(nodes: Map<string, THREE.Object3D>, linkPoses: Record<string, number[]> | null) {
  if (!linkPoses) return
  for (const [name, pose] of Object.entries(linkPoses)) {
    const node = nodes.get(name)
    if (!node || pose.length < 7) continue
    node.position.set(pose[0], pose[1], pose[2])
    // Link pose quaternion is [w, x, y, z]; Three.js Quaternion.set takes (x, y, z, w)
    node.quaternion.set(pose[4], pose[5], pose[6], pose[3])
  }
}

function GlbViewport({
  assetUrl,
  linkPoses,
  active,
  cameraPosition,
  cameraTarget,
}: {
  assetUrl: string
  linkPoses: Record<string, number[]> | null
  active: boolean
  cameraPosition?: [number, number, number]
  cameraTarget?: [number, number, number]
}) {
  const containerRef = useRef<HTMLDivElement>(null)
  const nodesRef = useRef<Map<string, THREE.Object3D>>(new Map())
  const latestPosesRef = useRef<Record<string, number[]> | null>(linkPoses)
  latestPosesRef.current = linkPoses
  const [loadError, setLoadError] = useState("")

  useEffect(() => {
    const el = containerRef.current
    if (!el || !assetUrl) return

    const scene = new THREE.Scene()
    const isDark = window.matchMedia("(prefers-color-scheme: dark)").matches
    scene.background = new THREE.Color(isDark ? 0x18181b : 0xf4f4f5)

    // Robotics Z-up world wrapped into Three.js Y-up camera space
    const world = new THREE.Group()
    world.rotation.x = -Math.PI / 2
    scene.add(world)

    const grid = new THREE.GridHelper(2.0, 20, isDark ? 0x3f3f46 : 0xd4d4d8, isDark ? 0x27272a : 0xe4e4e7)
    scene.add(grid)

    const camera = new THREE.PerspectiveCamera(42, el.clientWidth / Math.max(1, el.clientHeight), 0.02, 20)
    const camPos = cameraPosition ?? [1.05, 0.85, 0.95]
    const camTgt = cameraTarget ?? [0.15, 0.42, 0.0]
    camera.position.set(camPos[0], camPos[1], camPos[2])

    const renderer = new THREE.WebGLRenderer({ antialias: true })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
    renderer.setSize(el.clientWidth, el.clientHeight)
    el.appendChild(renderer.domElement)

    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.target.set(camTgt[0], camTgt[1], camTgt[2])
    controls.update()

    scene.add(new THREE.AmbientLight(0xffffff, 0.75))
    const key = new THREE.DirectionalLight(0xffffff, 1.1)
    key.position.set(2.5, 4.0, 2.0)
    scene.add(key)
    const fill = new THREE.DirectionalLight(0x93c5fd, 0.45)
    fill.position.set(-2.0, 1.5, -2.0)
    scene.add(fill)

    const loader = new GLTFLoader()
    loader.load(
      assetUrl,
      (gltf) => {
        setLoadError("")
        const map = new Map<string, THREE.Object3D>()
        const directChildren = [...gltf.scene.children]
        for (const child of directChildren) {
          if (!child.name) {
            world.add(child)
            continue
          }
          // Preserve each link mesh's baked local geometry offset inside a frame group.
          const frame = new THREE.Group()
          frame.name = `${child.name}__frame`
          frame.add(child)
          world.add(frame)
          map.set(child.name, frame)
        }
        nodesRef.current = map
        applyLinkPoses(map, latestPosesRef.current)
      },
      undefined,
      () => setLoadError(`Could not load 3D mesh (${assetUrl}).`),
    )

    const ro = new ResizeObserver(() => {
      if (!el.clientWidth || !el.clientHeight) return
      camera.aspect = el.clientWidth / el.clientHeight
      camera.updateProjectionMatrix()
      renderer.setSize(el.clientWidth, el.clientHeight)
    })
    ro.observe(el)

    let raf = 0
    const tick = () => {
      raf = requestAnimationFrame(tick)
      controls.update()
      renderer.render(scene, camera)
    }
    tick()

    return () => {
      cancelAnimationFrame(raf)
      ro.disconnect()
      controls.dispose()
      renderer.dispose()
      if (renderer.domElement.parentNode === el) el.removeChild(renderer.domElement)
    }
  }, [assetUrl])

  useEffect(() => {
    if (!active || !linkPoses) return
    applyLinkPoses(nodesRef.current, linkPoses)
  }, [active, linkPoses])

  return (
    <div className="twin-canvas-wrap" ref={containerRef}>
      {loadError && <p className="twin-error">{loadError}</p>}
    </div>
  )
}
