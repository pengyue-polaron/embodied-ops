import { useState } from "react"
import { Camera } from "@/components/overview"
import { FormMessage } from "@/components/feedback"
import { Button } from "@/components/ui/button"
import { ReferenceOverlay, type CameraImage } from "@/components/reference-overlay"
import { usePoll } from "@/lib/api"
import { isCameraLive, isCameraOnline, type CameraDescriptor, type Telemetry } from "@/lib/contracts"

const views = {
  raw: "Raw recording",
  dataset: "LeRobot crop",
  model: "Model input",
  reference: "Reference overlay",
} as const
type View = keyof typeof views
type Preview = {
  view: Exclude<View, "reference">
  source: "live" | "last_input"
  timestamp_ms?: number
  task?: string
  roi?: { x: number; y: number; width: number; height: number }
  [cameraId: string]: unknown
}

function isCameraImage(value: unknown): value is CameraImage {
  return (
    typeof value === "object"
    && value !== null
    && typeof (value as CameraImage).src === "string"
    && typeof (value as CameraImage).width === "number"
    && typeof (value as CameraImage).height === "number"
  )
}

function formatCameraLabel(id: string): string {
  return id.replace(/[-_]+/g, " ").replace(/\b\w/g, (ch) => ch.toUpperCase())
}

export function InferenceCameraPreview({ active, telemetry, cameras }: {
  active: boolean
  telemetry: Telemetry | null
  cameras?: CameraDescriptor[]
}) {
  const [view, setView] = useState<View>("raw")
  const liveView = view === "reference" ? "dataset" : view
  const { value, error } = usePoll<Preview>(`/api/inference/cameras/${liveView}`, 350, active)
  const preview = value?.view === liveView ? value : null
  const roi = preview?.roi
  const region = roi ? `${roi.width}×${roi.height} at x=${roi.x}, y=${roi.y}` : ""
  const time = preview?.timestamp_ms
    ? new Date(preview.timestamp_ms).toLocaleTimeString() : ""

  const labelById = new Map((cameras ?? []).map((cam) => [cam.id, cam.label]))
  const previewCameraIds = preview
    ? Object.entries(preview)
        .filter(([, entry]) => isCameraImage(entry))
        .map(([id]) => id)
    : []
  const cameraIds = Array.from(
    new Set([
      ...(cameras ?? []).map((cam) => cam.id),
      ...previewCameraIds,
      ...Object.keys(telemetry?.cameras ?? {}),
    ]),
  )
  const primaryCamera = cameraIds.includes("front") ? "front" : cameraIds[0]

  return (
    <section className="workspace-section" aria-label="Camera framing">
      <div className="field-form">
        <div className="workflow-actions" aria-label="Camera view">
          {(Object.keys(views) as View[]).map((item) => (
            <Button key={item} size="sm" variant={view === item ? "secondary" : "ghost"}
              aria-pressed={view === item} onClick={() => setView(item)}>{views[item]}</Button>
          ))}
          {view === "model" && preview && <span className="muted">
            {preview.source === "last_input"
              ? ["Last input", preview.task, time].filter(Boolean).join(" · ")
              : "Live preview"}
          </span>}
        </div>
        {error && <FormMessage message={{ text: "Framing preview unavailable.", error: true }} />}
        <ReferenceOverlay active={active && view === "reference"}>
          {(reference, opacity) => (
            <div className="camera-previews" aria-label="Camera views">
                {cameraIds.map((name) => {
                  const label = labelById.get(name) ?? formatCameraLabel(name)
                  const rawFrame = preview?.[name]
                  const frame = isCameraImage(rawFrame) ? rawFrame : undefined
                  if (error && view === "raw") {
                    const camEntry = telemetry?.cameras?.[name]
                    return <Camera key={name} name={name} title={label} live={isCameraLive(camEntry)}
                      online={isCameraOnline(camEntry, telemetry?.devices?.[name])} active={active} />
                  }
                  const referenceTarget = reference?.camera_id ?? primaryCamera
                  return (
                    <section className="workspace-section camera" key={name} aria-label={label}>
                      <header className="section-heading"><h2>{label}</h2>
                        {frame && <span className="muted">{frame.width}×{frame.height}</span>}
                      </header>
                      <div className="camera-frame camera-frame-overlay">
                        {frame ? <img src={frame.src} alt={`${label} · ${views[view]}`} />
                          : <p>{error ? "No frame" : "Waiting for camera frame"}</p>}
                        {view === "reference" && name === referenceTarget && frame && reference
                          && reference.width === frame.width && reference.height === frame.height
                          && <img className="reference-image" src={reference.src} alt=""
                            style={{ opacity }} aria-hidden="true" />}
                      </div>
                      {view === "raw" && name === primaryCamera && frame && region && <p className="muted">{region}</p>}
                    </section>
                  )
                })}
            </div>
          )}
        </ReferenceOverlay>
      </div>
    </section>
  )
}
