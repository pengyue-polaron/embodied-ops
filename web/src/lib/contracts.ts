export type InputAction = { id: string; label: string; tone: string }
export type Progress = {
  id: string
  label: string
  current: number | null
  total: number | null
  phase: string
  detail: string
}

export type Workflow = {
  active: boolean
  state: string
  workflow: string
  name: string
  run_id: string
  revision: number
  input_revision: number
  input_phase: string
  input_detail: string
  status_line: string
  input_actions: InputAction[]
  progress: Progress[]
}
export type WorkflowStatus = Workflow & {
  logs: string[]
  control_enabled: boolean
  exit_code: number | null
}
export type CollectionStatus = (Workflow & { available: true }) | { available: false; error: string }

export type CameraDescriptor = { id: string; label: string }
export type Viewer3DKind = "none" | "three_glb"

export type WorkspaceCapabilities = {
  robot_id: string
  title: string
  subtitle?: string
  auth_enabled: boolean
  control_enabled?: boolean
  features?: string[]
  cameras?: CameraDescriptor[]
  viewer_3d?: Viewer3DKind
  model_asset_url?: string | null
  default_tab?: string
}

export type StatusTone = "ok" | "warning" | "error" | "neutral"
export type StatusBadge = { text: string; tone?: StatusTone }
export type StatusGroup = { label: string; badges: StatusBadge[] }

export type CameraName = string
export type CameraHealthEntry = {
  live?: boolean
  online?: boolean
  preview_fps?: number | null
  age_s?: number | null
  error?: string | null
}

export type Diagnostic = {
  name: string
  level: number
  message: string
  values: Record<string, string>
}
export type Transform = {
  parent: string
  child: string
  static: boolean
  position: number[]
  quaternion: number[]
}
export type RosLog = { seconds: number; level: number; name: string; message: string }
export type ArmPresence = Record<string, boolean | null>

export type TwinArmState = {
  label: string
  joints: string[]
  q_rad: number[]
  limits_deg?: { min: number[]; max: number[] }
  gripper_open_frac?: number | null
  tcp: { position: number[]; quat_wxyz: number[] }
  move_skill?: string
  move_arg_key?: string
  include_side?: boolean
}

export type TwinState = {
  available: boolean
  pose_source: string
  collision?: boolean
  reason?: string
  min_desk_clearance_mm?: number | null
  min_self_clearance_mm?: number | null
  ik_backend?: string | null
  arms?: Record<string, TwinArmState>
  link_poses?: Record<string, number[]>
  camera_position?: [number, number, number]
  camera_target?: [number, number, number]
  error?: string | null
}

export type RuntimeAlert = {
  active: boolean
  level?: string
  title?: string
  message?: string
  detail?: string
}

export type Telemetry = {
  backend?: string
  status_groups?: StatusGroup[]
  cameras: Record<string, boolean | CameraHealthEntry>
  devices?: Record<string, boolean | null>
  workflow?: CollectionStatus | Workflow
  control_enabled?: boolean
  robot_live: boolean
  leader_positions?: Record<string, number> | null
  diagnostics?: Diagnostic[]
  transforms?: Transform[]
  logs?: RosLog[]
  twin?: TwinState
  skill_server?: { online: boolean; backend?: string | null; url?: string; error?: string | null }
  alert?: RuntimeAlert | null
}

export type SignalSources = (number[] | null)[]
export type SignalSample = [sequence: number, time: number, joints: SignalSources, gripper: SignalSources]
export type BimanualSignalSample = {
  seq: number
  t: number
  left_leader: number[] | null
  left_follower: number[] | null
  right_leader: number[] | null
  right_follower: number[] | null
  left_gripper: number[] | null
  right_gripper: number[] | null
}
export type SignalGroupSpec = {
  label: string
  unit: string
  joints: string[]
  sources: string[]
}
export type GroupedSignalSample = {
  seq: number
  t: number
  values: Record<string, SignalSources>
}
export type SignalWindow = {
  joints: string[]
  groups?: Record<string, SignalGroupSpec>
  latest: number
  oldest: number
  samples: (SignalSample | BimanualSignalSample | GroupedSignalSample)[]
}

export type FieldValue = string | boolean
export type FormValues = Record<string, FieldValue>
export type Option = { value: string; label?: string; depends_value?: string }
export type WorkflowField = {
  name: string
  label: string
  type: "select" | "checkbox" | "text" | "combobox" | "number"
  required?: boolean
  placeholder?: string
  options?: Option[]
  depends_on?: string
  default?: FieldValue | null
}
export type WorkflowForm = {
  id: string
  label: string
  submit_label: string
  title?: string
  eyebrow?: string
  tone?: string
  confirm?: string
  fields: WorkflowField[]
}
export type Catalog = {
  workflows: WorkflowForm[]
  camera_controls: { label: string; workflow: string; values: FormValues; confirm?: string; tone?: string }[]
}

export type SkillSpecItem = {
  name: string
  description: string
  access: "read" | "mutate" | "control"
  input_schema?: Record<string, unknown>
}
export type SkillCatalogResponse = {
  ok: boolean
  robot_id: string
  gate?: { state: string; busy: boolean; active_skill: string | null }
  skills: SkillSpecItem[]
}

export const inputGate = (workflow: Workflow) => `${workflow.run_id}:${workflow.input_revision}`

export function isCameraLive(entry: boolean | CameraHealthEntry | undefined): boolean {
  if (typeof entry === "boolean") return entry
  return entry?.live === true
}

export function isCameraOnline(entry: boolean | CameraHealthEntry | undefined, fallback?: boolean | null): boolean | null {
  if (typeof entry === "object" && entry !== null) {
    if (typeof entry.online === "boolean") return entry.online
    if (typeof entry.live === "boolean") return entry.live
  }
  if (typeof fallback === "boolean") return fallback
  if (typeof entry === "boolean") return entry
  return null
}

export function normalizeWorkflow(raw: Telemetry["workflow"]): CollectionStatus | undefined {
  if (!raw) return undefined
  if ("available" in raw) return raw
  return { ...raw, available: true }
}
