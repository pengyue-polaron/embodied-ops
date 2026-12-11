import { useState } from "react"
import { Camera } from "@/components/overview"
import { FormMessage } from "@/components/feedback"
import { Button } from "@/components/ui/button"
import { ReferenceOverlay, type CameraImage } from "@/components/reference-overlay"
import { usePoll } from "@/lib/api"
import type { Telemetry } from "@/lib/contracts"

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
  roi: { x: number; y: number; width: number; height: number }
  front: CameraImage
  wrist: CameraImage
}

export function InferenceCameraPreview({ active, telemetry }: {
  active: boolean
  telemetry: Telemetry | null
}) {
  const [view, setView] = useState<View>("raw")
  const liveView = view === "reference" ? "dataset" : view
  const { value, error } = usePoll<Preview>(`/api/inference/cameras/${liveView}`, 350, active)
  const preview = value?.view === liveView ? value : null
  const roi = preview?.roi
  const region = roi ? `${roi.width}×${roi.height} at x=${roi.x}, y=${roi.y}` : ""
  const time = preview?.timestamp_ms
    ? new Date(preview.timestamp_ms).toLocaleTimeString() : ""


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
                {(["front", "wrist"] as const).map((name) => {
                  const label = name === "front" ? "Agent View" : "Wrist View"
                  const frame = preview?.[name]
                  if (error && view === "raw") {
                    return <Camera key={name} name={name} title={label} live={telemetry?.cameras[name] === true}
                      online={telemetry?.devices?.[name]} active={active} />
                  }
                  return (
                    <section className="workspace-section camera" key={name} aria-label={label}>
                      <header className="section-heading"><h2>{label}</h2>
                        {frame && <span className="muted">{frame.width}×{frame.height}</span>}
                      </header>
                      <div className="camera-frame camera-frame-overlay">
                        {frame ? <img src={frame.src} alt={`${label} · ${views[view]}`} />
                          : <p>{error ? "No frame" : "Waiting for camera pair"}</p>}
                        {view === "reference" && name === "front" && frame && reference
                          && reference.width === frame.width && reference.height === frame.height
                          && <img className="reference-image" src={reference.src} alt=""
                            style={{ opacity }} aria-hidden="true" />}
                      </div>
                      {view === "raw" && name === "front" && frame && <p className="muted">{region}</p>}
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
