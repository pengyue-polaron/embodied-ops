import { useEffect, useRef, useState, useSyncExternalStore } from "react"
import { AlertTriangle, Box, Maximize, Minimize, Video, VideoOff, X } from "lucide-react"
import { Collection } from "@/components/collection"
import { FormMessage, Status, type Confirm, type Tone } from "@/components/feedback"
import { Button } from "@/components/ui/button"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { json, useCommand, usePoll } from "@/lib/api"
import type { useCatalog } from "@/lib/catalog"
import {
  isCameraLive,
  isCameraOnline,
  normalizeWorkflow,
  type ArmPresence,
  type CameraDescriptor,
  type CameraHealthEntry,
  type Diagnostic,
  type Telemetry,
  type Transform,
  type WorkspaceCapabilities,
} from "@/lib/contracts"

const systemTheme = window.matchMedia("(prefers-color-scheme: dark)")
export function subscribeTheme(update: () => void) {
  systemTheme.addEventListener("change", update)
  return () => systemTheme.removeEventListener("change", update)
}
export const isDark = () => systemTheme.matches

export function Overview({
  capabilities,
  telemetry,
  active,
  registry,
  confirm,
  openOperations,
  openTwin,
}: {
  capabilities: WorkspaceCapabilities
  telemetry: Telemetry | null
  active: boolean
  registry: ReturnType<typeof useCatalog>
  confirm: Confirm
  openOperations: () => void
  openTwin?: () => void
}) {
  const [showDiagnostics, setShowDiagnostics] = useState(false)
  const features = new Set(capabilities.features ?? [])
  const hasCollection = features.has("collection")
  const hasDevicesEndpoint = features.has("devices")
  const cameraList: CameraDescriptor[] =
    capabilities.cameras && capabilities.cameras.length > 0
      ? capabilities.cameras
      : Object.keys(telemetry?.cameras ?? {}).map((id) => ({ id, label: id }))
  const workflowStatus = normalizeWorkflow(telemetry?.workflow)
  const controlEnabled = telemetry?.control_enabled ?? capabilities.control_enabled ?? true

  return (
    <div className="collection-page">
      {telemetry?.alert?.active && <AlertBanner alert={telemetry.alert} />}
      {telemetry?.sides ? (
        <BimanualStatus telemetry={telemetry} openTwin={openTwin} />
      ) : (
        <ArmStatus telemetry={telemetry} active={active && hasDevicesEndpoint} />
      )}
      <div className="overview-grid">
        {hasCollection && (
          <Collection
            status={workflowStatus}
            enabled={controlEnabled === true}
            registry={registry}
            confirm={confirm}
            openOperations={openOperations}
          />
        )}
        <div className="capture-preview">
          {cameraList.length > 0 && (
            <section aria-label="Camera views">
              <CameraControls
                capabilities={capabilities}
                telemetry={telemetry}
                registry={registry}
                openOperations={openOperations}
              />
              <div className="camera-previews" data-count={cameraList.length}>
                {cameraList.map((cam) => {
                  const entry = telemetry?.cameras?.[cam.id]
                  const healthObj = typeof entry === "object" && entry !== null ? entry : undefined
                  return (
                    <Camera
                      key={cam.id}
                      name={cam.id}
                      title={cam.label}
                      live={isCameraLive(entry)}
                      online={isCameraOnline(entry, telemetry?.devices?.[cam.id])}
                      meta={healthObj}
                      active={active}
                    />
                  )
                })}
              </div>
            </section>
          )}
          <details
            className="preview-diagnostics"
            open={!hasCollection || undefined}
            onToggle={(event) => setShowDiagnostics(event.currentTarget.open)}
          >
            <summary>
              Diagnostics{capabilities.viewer_3d === "viser" ? " & 3D view" : ""}
            </summary>
            {(showDiagnostics || !hasCollection) && (
              <Inspector
                capabilities={capabilities}
                telemetry={telemetry}
                active={active}
              />
            )}
          </details>
        </div>
      </div>
    </div>
  )
}

function AlertBanner({ alert }: { alert: NonNullable<Telemetry["alert"]> }) {
  const command = useCommand()
  return (
    <div className="runtime-alert" role="alert">
      <div className="runtime-alert-body">
        <AlertTriangle size={16} aria-hidden="true" />
        <div>
          <strong>{alert.title || "Runtime alert"}</strong>
          {alert.message && <p>{alert.message}</p>}
          {alert.detail && <p className="muted">{alert.detail}</p>}
        </div>
      </div>
      <Button
        variant="ghost"
        size="icon-sm"
        disabled={command.pending}
        aria-label="Dismiss alert"
        onClick={() => void command.run(async () => { await json("/api/alert/dismiss", { values: {} }) })}
      >
        <X size={15} />
      </Button>
    </div>
  )
}

function BimanualStatus({ telemetry, openTwin }: { telemetry: Telemetry; openTwin?: () => void }) {
  const sides = telemetry.sides ?? {}
  const twin = telemetry.twin
  return (
    <div className="bimanual-bar">
      <dl className="device-bar" aria-label="Bimanual arm status">
        {(["left", "right"] as const).map((side) => {
          const info = sides[side]
          return (
            <div key={side}>
              <dt>{side === "left" ? "Left Pair" : "Right Pair"}</dt>
              <dd>
                <Status tone={info?.online ? "ok" : "neutral"}>
                  {info?.online ? `${info.rate_hz.toFixed(0)} Hz` : "Idle"}
                </Status>
              </dd>
              <dd>
                <Status tone={info?.online ? "ok" : "neutral"}>
                  {info?.arm_rms_deg != null ? `RMS ${info.arm_rms_deg.toFixed(1)}°` : "No telemetry"}
                </Status>
              </dd>
            </div>
          )
        })}
        {twin?.available && (
          <div>
            <dt>Clearance</dt>
            <dd>
              <Status tone={twin.collision ? "error" : "ok"}>
                {twin.collision
                  ? "Collision"
                  : twin.min_desk_clearance_mm != null
                    ? `Desk ${twin.min_desk_clearance_mm.toFixed(0)} mm`
                    : "Clear"}
              </Status>
            </dd>
            <dd>
              <Status tone={twin.collision ? "error" : "neutral"}>
                {twin.min_self_clearance_mm != null ? `Self ${twin.min_self_clearance_mm.toFixed(0)} mm` : twin.pose_source}
              </Status>
            </dd>
          </div>
        )}
        {telemetry.skill_server && (
          <div>
            <dt>Skill Server</dt>
            <dd>
              <Status tone={telemetry.skill_server.online ? "ok" : "neutral"}>
                {telemetry.skill_server.online
                  ? `Online (${telemetry.skill_server.backend || "ready"})`
                  : "Offline"}
              </Status>
            </dd>
          </div>
        )}
      </dl>
      {openTwin && (
        <Button variant="secondary" size="sm" onClick={openTwin}>
          <Box size={14} />Open 3D Twin &amp; IK
        </Button>
      )}
    </div>
  )
}

function ArmStatus({ telemetry, active }: { telemetry: Telemetry | null; active: boolean }) {
  const { value: presence } = usePoll<ArmPresence>("/api/devices", 1500, active)

  return (
    <dl className="device-bar" aria-label="Arm status">
      {(["leader", "follower"] as const).map((arm) => (
        <div key={arm}>
          <dt>{arm === "leader" ? "SO Leader" : "A1 Follower"}</dt>
          <dd>
            <Status tone={presence?.[arm] ? "ok" : "neutral"}>
              {presence?.[arm] === true ? "USB detected" : presence?.[arm] === false ? "USB missing" : "USB unknown"}
            </Status>
          </dd>
          <dd>
            <Status tone={telemetry?.devices?.[arm] ? "ok" : "neutral"}>
              {telemetry?.devices?.[arm] === true ? "Live feedback" : telemetry?.devices?.[arm] === false ? "No feedback" : "Feedback unknown"}
            </Status>
          </dd>
        </div>
      ))}
    </dl>
  )
}

function CameraControls({
  capabilities,
  telemetry,
  registry,
  openOperations,
}: {
  capabilities: WorkspaceCapabilities
  telemetry: Telemetry | null
  registry: ReturnType<typeof useCatalog>
  openOperations: () => void
}) {
  const command = useCommand()
  const [submitted, setSubmitted] = useState("")
  const wf = normalizeWorkflow(telemetry?.workflow)
  const workflow = wf?.available ? wf : null
  const run = workflow ? `${workflow.run_id}:${workflow.revision}` : ""
  const controlEnabled = telemetry?.control_enabled ?? capabilities.control_enabled ?? true
  const busy = !controlEnabled || !workflow || command.pending || run === submitted
  const startCamera = registry.catalog?.camera_controls.find(({ values }) => values.action === "start")
  const cams = capabilities.cameras ?? []
  const allLive = cams.length > 0 && cams.every((c) => isCameraLive(telemetry?.cameras?.[c.id]))
  const showStartCamera = startCamera && !workflow?.active && !allLive
  const deviceFailure = workflow?.state === "failed" && ["driver", "camera"].includes(workflow.workflow)
  const updating = workflow?.active && workflow.workflow === "camera"

  if (!showStartCamera && !deviceFailure && !updating && !command.message) return null
  return (
    <div className="device-actions">
      {showStartCamera && (
        <Button
          variant="secondary"
          size="sm"
          disabled={busy}
          onClick={() =>
            void command.run(async () => {
              await json("/api/start", { values: { workflow: startCamera.workflow, values: startCamera.values } })
              setSubmitted(run)
            })
          }
        >
          <Video />Start cameras
        </Button>
      )}
      {updating && <Status role="status">Updating cameras</Status>}
      {deviceFailure && (
        <Button variant="ghost" className="danger" size="sm" onClick={openOperations}>
          View device error
        </Button>
      )}
      <FormMessage message={command.message} />
    </div>
  )
}

export function Camera({
  name,
  title,
  live,
  online,
  meta,
  active,
}: {
  name: string
  title?: string
  live: boolean
  online?: boolean | null
  meta?: CameraHealthEntry
  active: boolean
}) {
  const heading = title || name
  const section = useRef<HTMLElement>(null)
  const [full, setFull] = useState(false)
  const [streamError, setStreamError] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const stream = active && live

  useEffect(() => {
    if (!stream || !streamError) return
    const timer = window.setTimeout(() => {
      setAttempt((value) => value + 1)
      setStreamError(false)
    }, 1000)
    return () => window.clearTimeout(timer)
  }, [stream, streamError])

  useEffect(() => {
    function update() {
      setFull(document.fullscreenElement === section.current)
    }
    document.addEventListener("fullscreenchange", update)
    return () => document.removeEventListener("fullscreenchange", update)
  }, [])

  async function toggleFullscreen() {
    try {
      if (document.fullscreenElement === section.current) await document.exitFullscreen()
      else await section.current?.requestFullscreen()
    } catch {
      setFull(document.fullscreenElement === section.current)
    }
  }

  const fpsBadge =
    live && meta?.preview_fps != null
      ? `${meta.preview_fps.toFixed(0)} fps`
      : null

  return (
    <section className="workspace-section camera" ref={section} aria-label={heading}>
      <header className="section-heading">
        <h2>{heading}</h2>
        <div className="row">
          {fpsBadge && <span className="meta-pill">{fpsBadge}</span>}
          <Status
            tone={(live && !streamError) || online ? "ok" : "neutral"}
            title={online && !live ? "Camera connected, waiting for synchronized frames" : undefined}
          >
            {live && !streamError ? "Live" : online ? "Connected" : online === false ? "No signal" : "Offline"}
          </Status>
          {document.fullscreenEnabled && (
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={full ? "Exit full screen" : `Expand ${heading}`}
              title={full ? "Exit full screen" : "Full screen"}
              onClick={() => void toggleFullscreen()}
            >
              {full ? <Minimize /> : <Maximize />}
            </Button>
          )}
        </div>
      </header>
      <div className="camera-frame">
        {stream && !streamError ? (
          <img
            key={attempt}
            src={`/camera/${name}`}
            alt={`${heading} live feed`}
            onError={() => setStreamError(true)}
          />
        ) : (
          <p>
            <VideoOff aria-hidden="true" size={18} />
            {stream && streamError ? "Reconnecting" : "Waiting for camera feed"}
          </p>
        )}
      </div>
    </section>
  )
}

function Inspector({
  capabilities,
  telemetry,
  active,
}: {
  capabilities: WorkspaceCapabilities
  telemetry: Telemetry | null
  active: boolean
}) {
  const hasViser = capabilities.viewer_3d === "viser"
  const [tab, setTab] = useState("diagnostics")
  return (
    <Tabs className="workspace-section inspector" value={tab} onValueChange={setTab}>
      <header className="section-heading">
        <TabsList variant="line" aria-label="Device diagnostics">
          <TabsTrigger value="diagnostics">Diagnostics</TabsTrigger>
          {hasViser && <TabsTrigger value="model">3D &amp; TF</TabsTrigger>}
        </TabsList>
        {tab === "model" && (
          <Status tone={telemetry?.robot_live ? "ok" : "neutral"}>
            {telemetry?.robot_live ? "Joint feedback live" : "No joint feedback"}
          </Status>
        )}
      </header>
      <TabsContent value="diagnostics" forceMount>
        <Diagnostics items={telemetry?.diagnostics ?? []} />
      </TabsContent>
      {hasViser && (
        <TabsContent value="model">
          {active && <Model frames={telemetry?.transforms ?? []} />}
        </TabsContent>
      )}
    </Tabs>
  )
}

const diagnosticTones: Tone[] = ["ok", "warning", "error", "error"]
const levels = ["OK", "Warning", "Error", "Stale"]

function Diagnostics({ items }: { items: Diagnostic[] }) {
  const [selection, setSelection] = useState("")
  const selected = items.find(({ name }) => name === selection) ?? items[0]
  if (!selected) return <p className="inline-empty">Waiting for diagnostics</p>
  const sorted = [...items].sort((a, b) => b.level - a.level || a.name.localeCompare(b.name))

  return (
    <div className="diagnostics">
      <div className="diagnostic-list" aria-label="Diagnostics">
        {sorted.map(({ name, level }) => (
          <Button
            key={name}
            variant="ghost"
            size="sm"
            aria-pressed={name === selected.name}
            onClick={() => setSelection(name)}
          >
            <Status tone={diagnosticTones[level]}>{name.replace(/^A1\//, "")}</Status>
          </Button>
        ))}
      </div>
      <section className="diagnostic-detail" aria-label={selected.name}>
        <h3>{selected.name}</h3>
        <p data-tone={diagnosticTones[selected.level]}>
          {levels[selected.level] || "Unknown"} · {selected.message}
        </p>
        <dl className="detail-list">
          {Object.entries(selected.values).map(([key, value]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </section>
    </div>
  )
}

function Model({ frames }: { frames: Transform[] }) {
  const dark = useSyncExternalStore(subscribeTheme, isDark)
  const socket = new URL("/model/socket", window.location.href)
  socket.protocol = window.location.protocol === "https:" ? "wss:" : "ws:"
  const query = new URLSearchParams({ websocket: socket.href })
  if (dark) query.set("darkMode", "")
  return (
    <>
      <iframe className="model-frame" title="3D model" src={`/model/?${query}`} />
      <details className="transforms">
        <summary>
          TF frames <span className="muted">{frames.length || ""}</span>
        </summary>
        {frames.length === 0 && <p className="inline-empty">No transforms available</p>}
        {frames.map(({ parent, child, static: retained, position, quaternion }) => (
          <details key={child}>
            <summary>
              {parent} → {child}
              {retained ? " · static" : ""}
            </summary>
            <code>
              XYZ (m) {position.map((value) => value.toFixed(3)).join(", ")} · Quaternion XYZW{" "}
              {quaternion.map((value) => value.toFixed(3)).join(", ")}
            </code>
          </details>
        ))}
      </details>
    </>
  )
}
