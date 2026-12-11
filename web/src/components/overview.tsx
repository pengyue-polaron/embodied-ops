import { useEffect, useRef, useState } from "react"
import { AlertTriangle, Maximize, Minimize, Pin, PinOff, Video, VideoOff, X } from "lucide-react"
import { Collection } from "@/components/collection"
import { FormMessage, Status, type Confirm, type Tone } from "@/components/feedback"
import { Button } from "@/components/ui/button"
import { json, useCommand } from "@/lib/api"
import type { useCatalog } from "@/lib/catalog"
import {
  isCameraLive,
  isCameraOnline,
  normalizeWorkflow,
  type CameraDescriptor,
  type CameraHealthEntry,
  type Diagnostic,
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
  onStartCameras,
  cameraMessage,
}: {
  capabilities: WorkspaceCapabilities
  telemetry: Telemetry | null
  active: boolean
  registry: ReturnType<typeof useCatalog>
  confirm: Confirm
  openOperations: () => void
  onStartCameras?: () => void
  cameraMessage?: { text: string; error?: boolean }
}) {
  const [showDiagnostics, setShowDiagnostics] = useState(false)
  const features = new Set(capabilities.features ?? [])
  const hasCollection = features.has("collection")
  const hasExports = features.has("collection_exports")
  const cameraList: CameraDescriptor[] =
    capabilities.cameras && capabilities.cameras.length > 0
      ? capabilities.cameras
      : Object.keys(telemetry?.cameras ?? {}).map((id) => ({ id, label: id }))
  const workflowStatus = normalizeWorkflow(telemetry?.workflow)
  const controlEnabled = telemetry?.control_enabled ?? capabilities.control_enabled ?? true
  const wf = workflowStatus?.available ? workflowStatus : null
  const cameraUpdating = wf?.active && wf.workflow === "camera"
  const deviceFailure = wf?.state === "failed" && ["driver", "camera"].includes(wf.workflow)

  const diagnostics = telemetry?.diagnostics ?? []
  const diagErrors = diagnostics.filter((d) => d.level >= 2).length
  const diagWarnings = diagnostics.filter((d) => d.level === 1).length

  return (
    <div className="collection-page">
      {telemetry?.alert?.active && <AlertBanner alert={telemetry.alert} />}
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
            <CameraGrid
              cameras={cameraList}
              telemetry={telemetry}
              active={active}
              cameraUpdating={cameraUpdating}
              deviceFailure={deviceFailure}
              onStartCameras={onStartCameras}
              openOperations={openOperations}
              cameraMessage={cameraMessage}
            />
          )}
          {diagnostics.length > 0 && (
            <details
              className="preview-diagnostics"
              onToggle={(event) => setShowDiagnostics(event.currentTarget.open)}
            >
              <summary>
                <span className="diagnostics-summary">
                  <span>Diagnostics</span>
                  {diagErrors > 0 ? (
                    <Status tone="error">{diagErrors} error{diagErrors > 1 ? "s" : ""}</Status>
                  ) : diagWarnings > 0 ? (
                    <Status tone="warning">{diagWarnings} warning{diagWarnings > 1 ? "s" : ""}</Status>
                  ) : (
                    <span className="meta-pill">{diagnostics.length} OK</span>
                  )}
                </span>
              </summary>
              {showDiagnostics && (
                <section className="workspace-section inspector panel-card" aria-label="Device diagnostics">
                  <Diagnostics items={diagnostics} />
                </section>
              )}
            </details>
          )}
        </div>
      </div>
    </div>
  )
}

export function CameraGrid({
  cameras,
  telemetry,
  active,
  cameraUpdating = false,
  deviceFailure = false,
  onStartCameras,
  openOperations,
  cameraMessage,
}: {
  cameras: CameraDescriptor[]
  telemetry: Telemetry | null
  active: boolean
  cameraUpdating?: boolean
  deviceFailure?: boolean
  onStartCameras?: () => void
  openOperations?: () => void
  cameraMessage?: { text: string; error?: boolean }
}) {
  const [pinnedId, setPinnedId] = useState<string | null>(null)
  const allowSpotlight = cameras.length >= 3
  const effectivePin = allowSpotlight && pinnedId && cameras.some((c) => c.id === pinnedId) ? pinnedId : null

  const anyOffline = cameras.some((cam) => !isCameraLive(telemetry?.cameras?.[cam.id]))
  const showToolbar = cameraUpdating || deviceFailure || (anyOffline && !!onStartCameras)

  function renderCamera(cam: CameraDescriptor) {
    const entry = telemetry?.cameras?.[cam.id]
    const healthObj = typeof entry === "object" && entry !== null ? entry : undefined
    const isPinned = effectivePin === cam.id
    return (
      <Camera
        key={cam.id}
        name={cam.id}
        title={cam.label}
        live={isCameraLive(entry)}
        online={isCameraOnline(entry, telemetry?.devices?.[cam.id])}
        meta={healthObj}
        active={active}
        pinned={allowSpotlight ? isPinned : undefined}
        onTogglePin={allowSpotlight ? () => setPinnedId(isPinned ? null : cam.id) : undefined}
      />
    )
  }

  return (
    <section aria-label="Camera views">
      {showToolbar && (
        <div className="cameras-toolbar">
          <span className="cameras-toolbar-label">
            Cameras ({cameras.filter((c) => isCameraLive(telemetry?.cameras?.[c.id])).length}/{cameras.length} live)
          </span>
          <div className="row">
            {cameraUpdating && <Status role="status">Starting cameras…</Status>}
            {deviceFailure && openOperations && (
              <Button variant="ghost" className="danger" size="sm" onClick={openOperations}>
                View device error
              </Button>
            )}
            {anyOffline && onStartCameras && !cameraUpdating && (
              <Button variant="secondary" size="sm" onClick={onStartCameras}>
                <Video size={13} />Start cameras
              </Button>
            )}
          </div>
        </div>
      )}
      <div
        className="camera-previews"
        data-count={cameras.length}
        data-multi={cameras.length >= 5 ? "true" : undefined}
        data-spotlight={effectivePin ? "true" : undefined}
      >
        {cameras.map(renderCamera)}
      </div>
      <FormMessage message={cameraMessage} />
    </section>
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

export function Camera({
  name,
  title,
  live,
  online,
  meta,
  active,
  pinned,
  onTogglePin,
}: {
  name: string
  title?: string
  live: boolean
  online?: boolean | null
  meta?: CameraHealthEntry
  active: boolean
  pinned?: boolean
  onTogglePin?: () => void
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
    <section
      className="workspace-section camera"
      data-pinned={pinned ? "true" : undefined}
      ref={section}
      aria-label={heading}
    >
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
          {onTogglePin && (
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={pinned ? `Unpin ${heading}` : `Spotlight ${heading}`}
              title={pinned ? "Exit spotlight" : "Spotlight camera"}
              onClick={onTogglePin}
            >
              {pinned ? <PinOff size={14} /> : <Pin size={14} />}
            </Button>
          )}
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
