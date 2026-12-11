import { useCallback, useEffect, useRef, useState } from "react"
import * as THREE from "three"
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js"
import { TransformControls } from "three/examples/jsm/controls/TransformControls.js"
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js"
import { ArrowRight, Crosshair, Maximize, Minimize, Move3d, Play, RotateCcw, Video, X } from "lucide-react"
import { CameraPipStrip } from "@/components/camera-pip"
import { FormMessage, Status, type Confirm } from "@/components/feedback"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { json, useCommand } from "@/lib/api"
import {
  normalizeWorkflow,
  type Telemetry,
  type TwinArmState,
  type TwinState,
  type WorkspaceCapabilities,
} from "@/lib/contracts"
import { useTheme, type ResolvedTheme } from "@/lib/theme"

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

type CameraPreset = "iso" | "front" | "side" | "top"

const radToDeg = (r: number) => (r * 180) / Math.PI
const degToRad = (d: number) => (d * Math.PI) / 180

export default function Twin3D({
  capabilities,
  telemetry,
  active,
  confirm,
  openOperations,
  onStartCameras,
  cameraMessage,
  skillServerBackends,
  onStartSkillServer,
  skillServerMessage,
}: {
  capabilities: WorkspaceCapabilities
  telemetry: Telemetry | null
  active: boolean
  confirm: Confirm
  openOperations?: () => void
  onStartCameras?: () => void
  cameraMessage?: { text: string; error?: boolean }
  skillServerBackends?: { value: string; label: string }[]
  onStartSkillServer?: (backend?: string) => void
  skillServerMessage?: { text: string; error?: boolean }
}) {
  const { theme } = useTheme()
  const twin: TwinState | undefined = telemetry?.twin
  const arms: Record<string, TwinArmState> = twin?.arms ?? {}
  const armIds = Object.keys(arms)
  const [selectedArm, setSelectedArm] = useState<string>("")
  const armId = armIds.includes(selectedArm) ? selectedArm : (armIds[0] ?? "")
  const activeArm = armId ? arms[armId] : undefined

  const [previewPoses, setPreviewPoses] = useState<Record<string, number[]> | null>(null)
  const [previewQ, setPreviewQ] = useState<number[] | null>(null)
  const [previewTcp, setPreviewTcp] = useState<number[] | null>(null)
  const [previewClearance, setPreviewClearance] = useState<ClearanceInfo | null>(null)
  const [previewCheckPending, setPreviewCheckPending] = useState(false)
  const [previewChecked, setPreviewChecked] = useState(false)
  const [ikInfo, setIkInfo] = useState<IkResult | null>(null)
  const [targetXYZ, setTargetXYZ] = useState<[string, string, string]>(["0.35", "0.00", "0.35"])
  const [initializedFor, setInitializedFor] = useState("")
  const [gizmoEnabled, setGizmoEnabled] = useState(true)
  const [showCameras, setShowCameras] = useState(false)
  const [full, setFull] = useState(false)
  const [cameraPreset, setCameraPreset] = useState<{ preset: CameraPreset; seq: number }>({
    preset: "iso",
    seq: 0,
  })
  const viewportWrapRef = useRef<HTMLDivElement>(null)
  const command = useCommand()

  // Latest seed/arm refs and epoch guard so async IK/FK never stomp a reset or arm switch
  const armIdRef = useRef(armId)
  armIdRef.current = armId
  const seedQRef = useRef<number[] | undefined>(previewQ ?? activeArm?.q_rad)
  seedQRef.current = previewQ ?? activeArm?.q_rad
  const poseEpochRef = useRef(0)

  const dragInFlightRef = useRef(false)
  const pendingDragTargetRef = useRef<{ pos: [number, number, number]; armId: string; epoch: number } | null>(null)

  const fkInFlightRef = useRef(false)
  const pendingFkRef = useRef<{ armId: string; armMap: Record<string, number[]>; epoch: number } | null>(null)

  useEffect(() => {
    if (!activeArm || initializedFor === armId) return
    setTargetXYZ([
      activeArm.tcp.position[0].toFixed(3),
      activeArm.tcp.position[1].toFixed(3),
      activeArm.tcp.position[2].toFixed(3),
    ])
    setInitializedFor(armId)
  }, [activeArm, armId, initializedFor])

  useEffect(() => {
    function onFsChange() {
      setFull(document.fullscreenElement === viewportWrapRef.current)
    }
    document.addEventListener("fullscreenchange", onFsChange)
    return () => document.removeEventListener("fullscreenchange", onFsChange)
  }, [])

  async function toggleFullscreen() {
    try {
      if (document.fullscreenElement === viewportWrapRef.current) await document.exitFullscreen()
      else await viewportWrapRef.current?.requestFullscreen()
    } catch {
      setFull(document.fullscreenElement === viewportWrapRef.current)
    }
  }

  const activePoses = previewPoses ?? twin?.link_poses ?? null
  const skillOnline = telemetry?.skill_server?.online === true
  const activeWf = normalizeWorkflow(telemetry?.workflow)
  const skillStarting = !!(
    activeWf?.available &&
    activeWf.active &&
    activeWf.workflow === "skill-server"
  )
  const busyWorkflow =
    activeWf?.available && activeWf.active && activeWf.workflow !== "skill-server"
      ? activeWf.workflow
      : null
  const transforms = telemetry?.transforms ?? []
  const displayTcp = ikInfo?.tcp.position ?? previewTcp ?? activeArm?.tcp.position ?? null

  const deltaMm = (() => {
    if (!previewPoses || !displayTcp || !activeArm?.tcp.position) return null
    const live = activeArm.tcp.position
    const dx = displayTcp[0] - live[0]
    const dy = displayTcp[1] - live[1]
    const dz = displayTcp[2] - live[2]
    return Math.hypot(dx, dy, dz) * 1000
  })()

  const gizmoTarget: [number, number, number] | null = (() => {
    const parsed = targetXYZ.map(Number)
    if (parsed.every((n) => Number.isFinite(n))) {
      return [parsed[0], parsed[1], parsed[2]]
    }
    return displayTcp ? [displayTcp[0], displayTcp[1], displayTcp[2]] : null
  })()

  function clearPreviewState() {
    poseEpochRef.current += 1
    pendingDragTargetRef.current = null
    pendingFkRef.current = null
    setPreviewPoses(null)
    setPreviewQ(null)
    setPreviewTcp(null)
    setPreviewClearance(null)
    setPreviewCheckPending(false)
    setPreviewChecked(false)
    setIkInfo(null)
  }

  function switchArm(next: string) {
    clearPreviewState()
    setSelectedArm(next)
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
    clearPreviewState()
    if (activeArm) {
      setTargetXYZ([
        activeArm.tcp.position[0].toFixed(3),
        activeArm.tcp.position[1].toFixed(3),
        activeArm.tcp.position[2].toFixed(3),
      ])
    }
  }

  function nudge(axis: 0 | 1 | 2, deltaM: number) {
    const base = ikInfo?.tcp.position ?? previewTcp ?? activeArm?.tcp.position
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
    const epoch = poseEpochRef.current
    setPreviewCheckPending(true)
    setPreviewChecked(false)
    try {
      await command.run(async () => {
        const res = await json<IkResult>("/api/ik/solve", {
          values: {
            arm: armId,
            position: pos,
            seed_q_rad: previewQ ?? activeArm?.q_rad,
          },
        })
        if (epoch !== poseEpochRef.current) return
        setIkInfo(res)
        setPreviewQ(res.q_rad)
        setPreviewTcp(res.tcp.position)
        setPreviewClearance(res.clearance ?? null)
        setPreviewChecked(res.ok && res.clearance?.collision !== true)
        if (res.link_poses) setPreviewPoses(res.link_poses)
      })
    } finally {
      if (epoch === poseEpochRef.current) setPreviewCheckPending(false)
    }
  }

  const flushDragIk = useCallback(
    async (req: { pos: [number, number, number]; armId: string; epoch: number }) => {
      if (!req.armId) return
      if (dragInFlightRef.current) {
        pendingDragTargetRef.current = req
        return
      }
      dragInFlightRef.current = true
      setPreviewCheckPending(true)
      setPreviewChecked(false)
      try {
        const res = await json<IkResult>("/api/ik/solve", {
          values: {
            arm: req.armId,
            position: req.pos,
            seed_q_rad: seedQRef.current,
          },
        })
        if (req.epoch === poseEpochRef.current && req.armId === armIdRef.current) {
          setIkInfo(res)
          setPreviewQ(res.q_rad)
          setPreviewTcp(res.tcp.position)
          setPreviewClearance(res.clearance ?? null)
          setPreviewChecked(res.ok && res.clearance?.collision !== true)
          if (res.link_poses) setPreviewPoses(res.link_poses)
        }
      } catch {
        // Keep drag smooth even when cursor briefly exits reachable workspace.
      } finally {
        dragInFlightRef.current = false
        const queued = pendingDragTargetRef.current
        if (queued && queued.epoch === poseEpochRef.current) {
          pendingDragTargetRef.current = null
          void flushDragIk(queued)
        } else {
          pendingDragTargetRef.current = null
          if (!fkInFlightRef.current) setPreviewCheckPending(false)
        }
      }
    },
    [],
  )

  const handleGizmoMove = useCallback(
    (pos: [number, number, number]) => {
      const currentArm = armIdRef.current
      if (!currentArm) return
      setTargetXYZ([pos[0].toFixed(3), pos[1].toFixed(3), pos[2].toFixed(3)])
      void flushDragIk({ pos, armId: currentArm, epoch: poseEpochRef.current })
    },
    [flushDragIk],
  )

  const flushFk = useCallback(
    async (req: { armId: string; armMap: Record<string, number[]>; epoch: number }) => {
      if (fkInFlightRef.current) {
        pendingFkRef.current = req
        return
      }
      fkInFlightRef.current = true
      setPreviewCheckPending(true)
      setPreviewChecked(false)
      try {
        const res = await json<FkResult>("/api/fk/check", {
          values: { arms: req.armMap },
        })
        if (req.epoch === poseEpochRef.current && req.armId === armIdRef.current) {
          if (res.link_poses) setPreviewPoses(res.link_poses)
          setPreviewClearance(res.clearance ?? null)
          setPreviewChecked(res.ok && res.clearance?.collision !== true)
          const tcp = res.arms?.[req.armId]?.tcp
          if (tcp) {
            setPreviewTcp(tcp.position)
            setTargetXYZ([
              tcp.position[0].toFixed(3),
              tcp.position[1].toFixed(3),
              tcp.position[2].toFixed(3),
            ])
          }
        }
      } catch {
        // Keep interactive slider responsive even if a single FK check fails.
      } finally {
        fkInFlightRef.current = false
        const queued = pendingFkRef.current
        if (queued && queued.epoch === poseEpochRef.current) {
          pendingFkRef.current = null
          void flushFk(queued)
        } else {
          pendingFkRef.current = null
          if (!dragInFlightRef.current) setPreviewCheckPending(false)
        }
      }
    },
    [],
  )

  function jogJoint(index: number, deg: number) {
    if (!activeArm || !armId) return
    const baseQ = [...(previewQ ?? activeArm.q_rad)]
    baseQ[index] = degToRad(deg)
    setPreviewQ(baseQ)
    setPreviewChecked(false)
    setPreviewCheckPending(true)
    setIkInfo(null)
    const armMap: Record<string, number[]> = {}
    for (const [id, state] of Object.entries(arms)) {
      armMap[id] = id === armId ? baseQ : state.q_rad
    }
    void flushFk({ armId, armMap, epoch: poseEpochRef.current })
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
      clearPreviewState()
    })
  }

  const displayedQ = previewQ ?? activeArm?.q_rad ?? []
  const jointLabels = activeArm?.joints ?? displayedQ.map((_, i) => `J${i + 1}`)
  const limits = activeArm?.limits_deg
  const hasClearance =
    twin?.collision === true ||
    twin?.min_desk_clearance_mm != null ||
    twin?.min_self_clearance_mm != null
  const hasCameras =
    (capabilities.cameras && capabilities.cameras.length > 0) ||
    Object.keys(telemetry?.cameras ?? {}).length > 0

  return (
    <div className="twin-grid">
      <div className="twin-viewport-card">
        <div className="twin-canvas-wrap" ref={viewportWrapRef}>
          <div className="twin-hud-left">
            <div className="hud-pill">
              <Status
                tone={
                  twin?.collision
                    ? "error"
                    : previewPoses
                      ? "warning"
                      : telemetry?.robot_live
                        ? "ok"
                        : "neutral"
                }
              >
                {previewPoses
                  ? deltaMm != null
                    ? `Preview · Δ${deltaMm.toFixed(0)} mm`
                    : "Preview"
                  : twin?.pose_source ?? "idle"}
              </Status>
              {displayTcp && (
                <code>
                  {displayTcp[0].toFixed(3)}, {displayTcp[1].toFixed(3)}, {displayTcp[2].toFixed(3)} m
                </code>
              )}
              {previewPoses && (
                <button
                  type="button"
                  className="hud-exit-btn"
                  title="Discard preview and return to live robot pose"
                  onClick={syncFromLive}
                >
                  <X size={11} />Exit
                </button>
              )}
            </div>
            {twin?.available && hasClearance && (
              <div className="hud-pill">
                <Status tone={twin.collision ? "error" : "ok"}>
                  {twin.collision
                    ? `Collision · ${twin.reason || "blocked"}`
                    : `Desk ${twin.min_desk_clearance_mm?.toFixed(0) ?? "—"} · Self ${twin.min_self_clearance_mm?.toFixed(0) ?? "—"} mm`}
                </Status>
              </div>
            )}
          </div>

          <div className="twin-hud-right">
            <div className="hud-toolbar" role="toolbar" aria-label="Viewport controls">
              {(["iso", "front", "side", "top"] as const).map((preset) => (
                <button
                  key={preset}
                  type="button"
                  className="hud-btn"
                  aria-pressed={cameraPreset.preset === preset}
                  onClick={() => setCameraPreset((cur) => ({ preset, seq: cur.seq + 1 }))}
                >
                  {preset[0].toUpperCase() + preset.slice(1)}
                </button>
              ))}
              <span className="hud-sep" aria-hidden="true" />
              <button
                type="button"
                className="hud-btn"
                aria-pressed={gizmoEnabled}
                title="Drag 3D RGB arrows to solve IK live"
                onClick={() => setGizmoEnabled((v) => !v)}
              >
                <Move3d size={12} />Gizmo
              </button>
              {hasCameras && !full && (
                <button
                  type="button"
                  className="hud-btn"
                  aria-pressed={showCameras}
                  title="Toggle live camera strip"
                  onClick={() => setShowCameras((v) => !v)}
                >
                  <Video size={12} />Cameras
                </button>
              )}
              <button
                type="button"
                className="hud-btn"
                title="Sync to live robot pose"
                onClick={syncFromLive}
              >
                <RotateCcw size={12} />Sync
              </button>
              {document.fullscreenEnabled && (
                <button
                  type="button"
                  className="hud-btn"
                  aria-label={full ? "Exit full screen" : "Full screen 3D view"}
                  title={full ? "Exit full screen" : "Full screen"}
                  onClick={() => void toggleFullscreen()}
                >
                  {full ? <Minimize size={12} /> : <Maximize size={12} />}
                </button>
              )}
            </div>
          </div>

          <GlbViewport
            assetUrl={capabilities.model_asset_url || ""}
            linkPoses={activePoses}
            active={active}
            theme={theme}
            cameraPosition={twin?.camera_position}
            cameraTarget={twin?.camera_target}
            cameraPreset={cameraPreset}
            gizmoEnabled={gizmoEnabled && !!activeArm}
            gizmoTarget={gizmoTarget}
            onGizmoMove={handleGizmoMove}
          />
        </div>

        {showCameras && !full && (
          <CameraPipStrip
            capabilities={capabilities}
            telemetry={telemetry}
            active={active && showCameras && !full}
            onStartCameras={onStartCameras}
            cameraMessage={cameraMessage}
          />
        )}
      </div>

      <div className="workspace-column">
        <section className="workspace-section twin-panel-card" aria-label="IK target planner">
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
              <Button variant="secondary" size="sm" onClick={() => nudge(1, 0.02)}>+Y 2cm</Button>
              <Button variant="secondary" size="sm" onClick={() => nudge(2, 0.02)}>+Z 2cm</Button>
              <Button variant="secondary" size="sm" onClick={() => nudge(0, -0.02)}>-X 2cm</Button>
              <Button variant="secondary" size="sm" onClick={() => nudge(1, -0.02)}>-Y 2cm</Button>
              <Button variant="secondary" size="sm" onClick={() => nudge(2, -0.02)}>-Z 2cm</Button>
            </div>
            <div className="workflow-actions">
              <Button size="sm" disabled={!activeArm || command.pending} onClick={() => void solveIk()}>
                <Crosshair size={13} />Solve IK
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={
                  !skillOnline ||
                  !previewQ ||
                  !previewChecked ||
                  previewCheckPending ||
                  previewClearance?.collision === true ||
                  command.pending
                }
                onClick={executePreview}
              >
                <Play size={13} />Execute
              </Button>
            </div>
            {!skillOnline && (
              <>
                <div className="inline-hint">
                  <span>
                    {skillStarting
                      ? "Starting Skill Server…"
                      : busyWorkflow
                        ? `Skill Server offline (${busyWorkflow} active)`
                        : "Skill Server offline (preview only)"}
                  </span>
                  <div className="row">
                    {!skillStarting &&
                      onStartSkillServer &&
                      (skillServerBackends && skillServerBackends.length > 0 ? (
                        skillServerBackends.map((opt) => (
                          <Button
                            key={opt.value}
                            variant={opt.value === "real" ? "outline" : "secondary"}
                            size="sm"
                            onClick={() => onStartSkillServer(opt.value)}
                          >
                            <Play size={12} />{opt.value === "real" ? "Real" : "Sim"}
                          </Button>
                        ))
                      ) : (
                        <Button variant="secondary" size="sm" onClick={() => onStartSkillServer()}>
                          <Play size={12} />Start
                        </Button>
                      ))}
                    {openOperations && (
                      <Button variant="ghost" size="sm" onClick={openOperations}>
                        Operations <ArrowRight size={12} />
                      </Button>
                    )}
                  </div>
                </div>
                <FormMessage message={skillServerMessage} />
              </>
            )}
            {ikInfo ? (
              <p className={ikInfo.ok && ikInfo.clearance?.collision !== true ? "muted" : "danger"} style={{ fontSize: "12px" }}>
                {ikInfo.ok && ikInfo.clearance?.collision !== true
                  ? "Solution clear"
                  : `Blocked (${ikInfo.clearance?.reason || "infeasible"})`} · pos{" "}
                {ikInfo.pos_err_mm.toFixed(1)} mm · rot {ikInfo.rot_err_deg.toFixed(1)}°
              </p>
            ) : previewClearance?.collision === true ? (
              <p className="danger" style={{ fontSize: "12px" }}>
                Blocked ({previewClearance.reason || "collision"})
              </p>
            ) : previewCheckPending ? (
              <p className="muted" style={{ fontSize: "12px" }}>Checking clearance…</p>
            ) : null}
            <FormMessage message={command.message} />
          </div>
        </section>

        <section className="workspace-section twin-panel-card" aria-label="FK joint jog">
          <header className="section-heading">
            <h2>FK Sliders{armIds.length > 1 && activeArm ? ` · ${activeArm.label}` : ""}</h2>
            <span className="muted" style={{ fontSize: "11px" }}>deg</span>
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
                    onChange={(e) => jogJoint(i, Number(e.currentTarget.value))}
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
  theme,
  cameraPosition,
  cameraTarget,
  cameraPreset,
  gizmoEnabled,
  gizmoTarget,
  onGizmoMove,
}: {
  assetUrl: string
  linkPoses: Record<string, number[]> | null
  active: boolean
  theme: ResolvedTheme
  cameraPosition?: [number, number, number]
  cameraTarget?: [number, number, number]
  cameraPreset: { preset: CameraPreset; seq: number }
  gizmoEnabled: boolean
  gizmoTarget: [number, number, number] | null
  onGizmoMove: (pos: [number, number, number]) => void
}) {
  const containerRef = useRef<HTMLDivElement>(null)
  const nodesRef = useRef<Map<string, THREE.Object3D>>(new Map())
  const latestPosesRef = useRef<Record<string, number[]> | null>(linkPoses)
  latestPosesRef.current = linkPoses
  const onGizmoMoveRef = useRef(onGizmoMove)
  onGizmoMoveRef.current = onGizmoMove

  const sceneRef = useRef<THREE.Scene | null>(null)
  const rendererRef = useRef<THREE.WebGLRenderer | null>(null)
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null)
  const orbitRef = useRef<OrbitControls | null>(null)
  const gridRef = useRef<THREE.GridHelper | null>(null)
  const transformRef = useRef<TransformControls | null>(null)
  const targetProxyRef = useRef<THREE.Mesh | null>(null)
  const proxyMatRef = useRef<THREE.MeshStandardMaterial | null>(null)
  const draggingRef = useRef(false)
  const [loadError, setLoadError] = useState("")

  useEffect(() => {
    const el = containerRef.current
    if (!el || !assetUrl) return

    const isDark = theme === "dark"
    const scene = new THREE.Scene()
    scene.background = new THREE.Color(isDark ? 0x16161a : 0xf5f5f7)
    sceneRef.current = scene

    // Robotics Z-up world wrapped into Three.js Y-up camera space
    const world = new THREE.Group()
    world.rotation.x = -Math.PI / 2
    scene.add(world)

    const axes = new THREE.AxesHelper(0.18)
    world.add(axes)

    const grid = new THREE.GridHelper(
      2.0,
      20,
      isDark ? 0x3b3b44 : 0xd4d4d8,
      isDark ? 0x23232a : 0xe4e4e7,
    )
    scene.add(grid)
    gridRef.current = grid

    const camera = new THREE.PerspectiveCamera(40, el.clientWidth / Math.max(1, el.clientHeight), 0.02, 20)
    const camPos = cameraPosition ?? [1.05, 0.85, 0.95]
    const camTgt = cameraTarget ?? [0.15, 0.42, 0.0]
    camera.position.set(camPos[0], camPos[1], camPos[2])
    cameraRef.current = camera

    const renderer = new THREE.WebGLRenderer({ antialias: true })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
    renderer.setSize(el.clientWidth, el.clientHeight)
    el.appendChild(renderer.domElement)
    rendererRef.current = renderer

    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.target.set(camTgt[0], camTgt[1], camTgt[2])
    controls.update()
    orbitRef.current = controls

    // Interactive TCP target marker + RGB TransformControls Gizmo in robot Z-up space
    const proxyGeo = new THREE.SphereGeometry(0.016, 18, 18)
    const proxyMat = new THREE.MeshStandardMaterial({
      color: isDark ? 0x34d399 : 0x15803d,
      emissive: isDark ? 0x10b981 : 0x166534,
      emissiveIntensity: 0.4,
      roughness: 0.3,
    })
    const targetProxy = new THREE.Mesh(proxyGeo, proxyMat)
    targetProxy.visible = false
    world.add(targetProxy)
    targetProxyRef.current = targetProxy
    proxyMatRef.current = proxyMat

    const transform = new TransformControls(camera, renderer.domElement)
    transform.setMode("translate")
    transform.setSpace("local")
    transform.setSize(0.55)
    scene.add(transform.getHelper())
    transformRef.current = transform

    let lastEmitMs = 0
    transform.addEventListener("dragging-changed", (event) => {
      const dragging = Boolean((event as { value?: unknown }).value)
      draggingRef.current = dragging
      controls.enabled = !dragging
      if (!dragging) {
        const p = targetProxy.position
        onGizmoMoveRef.current([
          Number(p.x.toFixed(4)),
          Number(p.y.toFixed(4)),
          Number(p.z.toFixed(4)),
        ])
      }
    })
    transform.addEventListener("objectChange", () => {
      if (!draggingRef.current) return
      const now = performance.now()
      if (now - lastEmitMs < 90) return
      lastEmitMs = now
      const p = targetProxy.position
      onGizmoMoveRef.current([
        Number(p.x.toFixed(4)),
        Number(p.y.toFixed(4)),
        Number(p.z.toFixed(4)),
      ])
    })

    scene.add(new THREE.AmbientLight(0xffffff, 0.78))
    const key = new THREE.DirectionalLight(0xffffff, 1.15)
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

    return () => {
      ro.disconnect()
      transform.detach()
      transform.dispose()
      if (gridRef.current) {
        gridRef.current.geometry.dispose()
        const mat = gridRef.current.material
        if (Array.isArray(mat)) mat.forEach((m) => m.dispose())
        else mat.dispose()
        gridRef.current = null
      }
      proxyGeo.dispose()
      proxyMat.dispose()
      controls.dispose()
      renderer.dispose()
      sceneRef.current = null
      rendererRef.current = null
      cameraRef.current = null
      orbitRef.current = null
      transformRef.current = null
      targetProxyRef.current = null
      proxyMatRef.current = null
      if (renderer.domElement.parentNode === el) el.removeChild(renderer.domElement)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [assetUrl])

  // Run WebGL animation loop ONLY while the 3D tab is active
  useEffect(() => {
    if (!active) return
    const renderer = rendererRef.current
    const scene = sceneRef.current
    const camera = cameraRef.current
    const controls = orbitRef.current
    const el = containerRef.current
    if (!renderer || !scene || !camera || !controls) return

    if (el && el.clientWidth > 0 && el.clientHeight > 0) {
      camera.aspect = el.clientWidth / el.clientHeight
      camera.updateProjectionMatrix()
      renderer.setSize(el.clientWidth, el.clientHeight)
    }

    let raf = 0
    const tick = () => {
      raf = requestAnimationFrame(tick)
      controls.update()
      renderer.render(scene, camera)
    }
    tick()
    return () => cancelAnimationFrame(raf)
  }, [active, assetUrl])

  // Keep Three.js background, grid, and target sphere synchronized with manual/system theme changes
  useEffect(() => {
    const scene = sceneRef.current
    if (!scene) return
    const isDark = theme === "dark"
    scene.background = new THREE.Color(isDark ? 0x16161a : 0xf5f5f7)
    if (gridRef.current) {
      scene.remove(gridRef.current)
      gridRef.current.geometry.dispose()
      const mat = gridRef.current.material
      if (Array.isArray(mat)) mat.forEach((m) => m.dispose())
      else mat.dispose()
      const nextGrid = new THREE.GridHelper(
        2.0,
        20,
        isDark ? 0x3b3b44 : 0xd4d4d8,
        isDark ? 0x23232a : 0xe4e4e7,
      )
      scene.add(nextGrid)
      gridRef.current = nextGrid
    }
    if (proxyMatRef.current) {
      proxyMatRef.current.color.setHex(isDark ? 0x34d399 : 0x15803d)
      proxyMatRef.current.emissive.setHex(isDark ? 0x10b981 : 0x166534)
    }
  }, [theme])

  // Apply link poses when live or preview updates
  useEffect(() => {
    if (!active || !linkPoses) return
    applyLinkPoses(nodesRef.current, linkPoses)
  }, [active, linkPoses])

  // Sync Gizmo attachment & target marker position (never fight active drag)
  useEffect(() => {
    const transform = transformRef.current
    const proxy = targetProxyRef.current
    if (!transform || !proxy) return
    if (gizmoEnabled && gizmoTarget) {
      if (!draggingRef.current) {
        proxy.position.set(gizmoTarget[0], gizmoTarget[1], gizmoTarget[2])
      }
      proxy.visible = true
      if (transform.object !== proxy) transform.attach(proxy)
    } else {
      proxy.visible = false
      transform.detach()
    }
  }, [gizmoEnabled, gizmoTarget])

  // Apply camera view presets (Iso / Front / Side / Top)
  useEffect(() => {
    if (cameraPreset.seq === 0) return
    const camera = cameraRef.current
    const controls = orbitRef.current
    if (!camera || !controls) return
    const tgt = cameraTarget ?? [0.15, 0.35, 0.0]
    const iso = cameraPosition ?? [1.05, 0.85, 0.95]
    controls.target.set(tgt[0], tgt[1], tgt[2])
    if (cameraPreset.preset === "iso") camera.position.set(iso[0], iso[1], iso[2])
    else if (cameraPreset.preset === "front") camera.position.set(1.45, tgt[1] + 0.12, 0.0)
    else if (cameraPreset.preset === "side") camera.position.set(tgt[0], tgt[1] + 0.12, 1.45)
    else if (cameraPreset.preset === "top") camera.position.set(tgt[0] + 0.01, 1.65, 0.0)
    controls.update()
  }, [cameraPreset, cameraPosition, cameraTarget])

  return (
    <div style={{ width: "100%", height: "100%" }} ref={containerRef}>
      {loadError && <p className="twin-error">{loadError}</p>}
    </div>
  )
}
