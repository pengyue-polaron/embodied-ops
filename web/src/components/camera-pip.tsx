import { Camera } from "@/components/overview"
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
}: {
  capabilities: WorkspaceCapabilities
  telemetry: Telemetry | null
  active: boolean
  onStartCameras?: () => void
}) {
  const cameraList: CameraDescriptor[] =
    capabilities.cameras && capabilities.cameras.length > 0
      ? capabilities.cameras
      : Object.keys(telemetry?.cameras ?? {}).map((id) => ({ id, label: id }))

  if (cameraList.length === 0) return null

  return (
    <div className="camera-pip-grid" aria-label="Live camera preview">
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
            onStartCameras={onStartCameras}
          />
        )
      })}
    </div>
  )
}
