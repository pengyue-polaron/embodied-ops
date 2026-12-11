import { useEffect, useRef, useState } from "react"
import { AlertTriangle, Maximize, Minimize, Video, VideoOff, X } from "lucide-react"
import { Collection } from "@/components/collection"
import { FormMessage, Status, type Confirm, type Tone } from "@/components/feedback"
import { Button } from "@/components/ui/button"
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
  type StatusGroup,
  type Telemetry,
  type WorkspaceCapabilities,
} from "@/lib/contracts"

export function Overview({
  capabilities,
  telemetry,
  active,
  registry,
  confirm,
  openOperations,
}: {
  capabilities: WorkspaceCapabilities
  telemetry: Telemetry | null
  active: boolean
  registry: ReturnType<typeof useCatalog>
  confirm: Confirm
  openOperations: () => void
}) {
  const [showDiagnostics, setShowDiagnostics] = useState(false)
  const features = new Set(capabilities.features ?? [])
  const hasCollection = features.has("collection")
  const hasExports = features.has("collection_exports")
  const hasDevicesEndpoint = features.has("devices")
  const cameraList: CameraDescriptor[] =
    capabilities.cameras && capabilities.cameras.length > 0
      ? capabilities.cameras
      : Object.keys(telemetry?.cameras ?? {}).map((id) => ({ id, label: id }))
  const workflowStatus = normalizeWorkflow(telemetry?.workflow)
  const controlEnabled = telemetry?.control_enabled ?? capabilities.control_enabled ?? true

  const cameraCommand = useCommand()
  const [cameraSubmitted, setCameraSubmitted] = useState("")
  const startCameraAction = registry.catalog?.camera_controls.find(({ values }) => values.action === "start")
  const wf = workflowStatus?.available ? workflowStatus : null
  const runKey = wf ? `${wf.run_id}:${wf.revision}` : ""
  const canStartCameras =
    controlEnabled === true &&
    !!startCameraAction &&
    !!wf &&
    !wf.active &&
    !cameraCommand.pending &&
    runKey !== cameraSubmitted

  function triggerStartCameras() {
    if (!canStartCameras || !startCameraAction) return
    void cameraCommand.run(async () => {
      await json("/api/start", {
        values: { workflow: startCameraAction.workflow, values: startCameraAction.values },
      })
      setCameraSubmitted(runKey)
    })
  }

  return (
    <div className="collection-page">
      {telemetry?.alert?.active && <AlertBanner alert={telemetry.alert} />}
      <StatusBar
        groups={telemetry?.status_groups}
        telemetry={telemetry}
        pollDevices={active && hasDevicesEndpoint}
      />
      <div className="overview-grid">
        {hasCollection && (
          <Collection
            status={workflowStatus}
            enabled={controlEnabled === true}
            pollExports={hasExports}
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
                      onStartCameras={canStartCameras ? triggerStartCameras : undefined}
                    />
                  )
                })}
              </div>
              <FormMessage message={cameraCommand.message} />
            </section>
          )}
          <details
            className="preview-diagnostics"
            onToggle={(event) => setShowDiagnostics(event.currentTarget.open)}
          >
            <summary>Diagnostics</summary>
            {showDiagnostics && (
              <section className="workspace-section inspector" aria-label="Device diagnostics">
                <Diagnostics items={telemetry?.diagnostics ?? []} />
              </section>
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

function StatusBar({
  groups,
  telemetry,
  pollDevices,
}: {
  groups?: StatusGroup[]
  telemetry: Telemetry | null
  pollDevices: boolean
}) {
  const { value: presence } = usePoll<ArmPresence>("/api/devices", 1500, pollDevices)

  const resolved: StatusGroup[] =
    groups && groups.length > 0
      ? groups.map((group) => {
          if (!presence) return group
          const key = group.label.toLowerCase().includes("leader")
            ? "leader"
            : group.label.toLowerCase().includes("follower")
              ? "follower"
              : null
          if (!key || !(key in presence)) return group
          const usb = presence[key]
          return {
            label: group.label,
            badges: [
              {
                text: usb === true ? "USB detected" : usb === false ? "USB missing" : "USB unknown",
                tone: usb ? "ok" : "neutral",
              },
              ...group.badges,
            ],
          }
        })
      : telemetry?.skill_server
        ? [
            {
              label: "Skill Server",
              badges: [
                {
                  text: telemetry.skill_server.online
                    ? `Online (${telemetry.skill_server.backend || "ready"})`
                    : "Offline",
                  tone: telemetry.skill_server.online ? "ok" : "neutral",
                },
              ],
            },
          ]
        : []

  if (resolved.length === 0) return null

  return (
    <dl className="device-bar" aria-label="Robot status">
      {resolved.map((group) => (
        <div key={group.label}>
          <dt>{group.label}</dt>
          {group.badges.map((badge, index) => (
            <dd key={index}>
              <Status tone={badge.tone ?? "neutral"}>{badge.text}</Status>
            </dd>
          ))}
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
  onStartCameras,
}: {
  name: string
  title?: string
  live: boolean
  online?: boolean | null
  meta?: CameraHealthEntry
  active: boolean
  onStartCameras?: () => void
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
      <div className="camera-frame" data-live={stream && !streamError ? "true" : "false"}>
        {stream && !streamError ? (
          <img
            key={attempt}
            src={`/camera/${name}`}
            alt={`${heading} live feed`}
            onError={() => setStreamError(true)}
          />
        ) : (
          <div className="camera-empty">
            <VideoOff aria-hidden="true" size={18} />
            <span>{stream && streamError ? "Reconnecting…" : "Camera offline"}</span>
            {onStartCameras && !stream && (
              <Button variant="secondary" size="sm" onClick={onStartCameras}>
                <Video size={13} />Start cameras
              </Button>
            )}
          </div>
        )}
      </div>
    </section>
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
