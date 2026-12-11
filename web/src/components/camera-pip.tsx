import { Video } from "lucide-react"
import { FormMessage } from "@/components/feedback"
import { Camera } from "@/components/overview"
import { Button } from "@/components/ui/button"
import {
  isCameraLive,
  isCameraOnline,
  type CameraDescriptor,
  type Telemetry,
  type WorkspaceCapabilities,
} from "@/lib/contracts"

export function CameraPipStrip({
  capabilities,
  telemetry,
  active,
  onStartCameras,
  cameraMessage,
}: {
  capabilities: WorkspaceCapabilities
  telemetry: Telemetry | null
  active: boolean
  onStartCameras?: () => void
  cameraMessage?: { text: string; error?: boolean }
}) {
  const cameraList: CameraDescriptor[] =
    capabilities.cameras && capabilities.cameras.length > 0
      ? capabilities.cameras
      : Object.keys(telemetry?.cameras ?? {}).map((id) => ({ id, label: id }))

  if (cameraList.length === 0) return null

  const liveCount = cameraList.filter((cam) => isCameraLive(telemetry?.cameras?.[cam.id])).length
  const anyOffline = liveCount < cameraList.length

  return (
    <div className="panel-card" aria-label="Live camera preview">
      {anyOffline && onStartCameras && (
        <div className="cameras-toolbar">
          <span className="cameras-toolbar-label">
            Cameras ({liveCount}/{cameraList.length} live)
          </span>
          <Button variant="secondary" size="sm" onClick={onStartCameras}>
            <Video size={13} />Start cameras
          </Button>
        </div>
      )}
      <div className="camera-pip-grid">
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
      <FormMessage message={cameraMessage} />
    </div>
  )
}
