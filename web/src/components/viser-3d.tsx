import { useSyncExternalStore } from "react"
import { Status } from "@/components/feedback"
import { isDark, subscribeTheme } from "@/components/overview"
import type { Telemetry } from "@/lib/contracts"

export default function Viser3D({
  telemetry,
  active,
}: {
  telemetry: Telemetry | null
  active: boolean
}) {
  const dark = useSyncExternalStore(subscribeTheme, isDark)
  const frames = telemetry?.transforms ?? []
  const socket = new URL("/model/socket", window.location.href)
  socket.protocol = window.location.protocol === "https:" ? "wss:" : "ws:"
  const query = new URLSearchParams({ websocket: socket.href })
  if (dark) query.set("darkMode", "")

  return (
    <div className="twin-grid">
      <div className="twin-viewport-card">
        <div className="section-heading">
          <h2>3D View</h2>
          <Status tone={telemetry?.robot_live ? "ok" : "neutral"}>
            {telemetry?.robot_live ? "Joint feedback live" : "No joint feedback"}
          </Status>
        </div>
        <div className="twin-canvas-wrap">
          {active && (
            <iframe
              className="viser-viewport-frame"
              title="3D View"
              src={`/model/?${query}`}
            />
          )}
        </div>
      </div>

      <div className="workspace-column">
        <section className="workspace-section" aria-label="TF frames">
          <header className="section-heading">
            <h2>TF frames</h2>
            <span className="muted">{frames.length}</span>
          </header>
          <div className="section-body tf-list">
            {frames.length === 0 && (
              <p className="inline-empty">No transforms available</p>
            )}
            {frames.map(({ parent, child, static: retained, position, quaternion }) => (
              <details key={child} className="tf-item">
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
          </div>
        </section>
      </div>
    </div>
  )
}
