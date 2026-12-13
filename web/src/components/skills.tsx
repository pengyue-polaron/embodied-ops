import { useEffect, useRef, useState } from "react"
import { ArrowRight, Home, OctagonX, ParkingCircle, Play, RefreshCw, Video } from "lucide-react"
import { CameraPipStrip } from "@/components/camera-pip"
import { FormMessage, Status, type Confirm } from "@/components/feedback"
import { SkillImage, type Bbox } from "@/components/skill-image"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { Textarea } from "@/components/ui/textarea"
import { json, useCommand, usePoll } from "@/lib/api"
import {
  normalizeWorkflow,
  type SkillCatalogResponse,
  type SkillSpecItem,
  type Telemetry,
  type WorkspaceCapabilities,
} from "@/lib/contracts"

type SkillHealth = {
  ok: boolean
  online?: boolean
  robot_id?: string
  backend?: string
  live?: boolean
  gate?: { state: string; busy: boolean; active_skill: string | null }
  error?: string
}

type GraspTarget = { frame_id: string; bbox_xyxy: Bbox }
type SkillState = { arm?: { gripper_open_fraction?: number; monotonic_s: number } }
type SkillResponse = { text: string; jpeg?: string; frameId?: string }

function takesGraspTarget(skill: SkillSpecItem) {
  return skill.name === "plan_grasp" || skill.name === "grasp_infer"
}

function parseJsonArgs(text: string): Record<string, unknown> {
  let parsed
  try {
    parsed = JSON.parse(text || "{}")
  } catch {
    throw new Error("Arguments must be valid JSON.")
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("Arguments must be a JSON object.")
  }
  return parsed
}

type JsonSchemaProp = {
  type?: string | string[]
  enum?: unknown[]
  default?: unknown
  minimum?: number
  maximum?: number
  description?: string
}

function primarySchemaType(prop: JsonSchemaProp): string {
  if (Array.isArray(prop.type)) {
    return prop.type.find((t) => t !== "null") ?? prop.type[0] ?? "string"
  }
  return prop.type ?? "string"
}

function schemaProperties(skill?: SkillSpecItem): [string, JsonSchemaProp][] {
  const props = skill?.input_schema?.properties
  if (!props || typeof props !== "object") return []
  return Object.entries(props as Record<string, JsonSchemaProp>)
}

function schemaRequired(skill?: SkillSpecItem): Set<string> {
  const req = skill?.input_schema?.required
  return new Set(Array.isArray(req) ? req.filter((x): x is string => typeof x === "string") : [])
}

function buildDefaults(skill: SkillSpecItem): Record<string, unknown> {
  const defaults: Record<string, unknown> = {}
  for (const [key, prop] of schemaProperties(skill)) {
    if (prop && "default" in prop && prop.default !== undefined) {
      defaults[key] = prop.default
    }
  }
  return defaults
}

function objectToFormDraft(
  skill: SkillSpecItem,
  obj: Record<string, unknown>,
): Record<string, string | boolean> {
  const draft: Record<string, string | boolean> = {}
  for (const [key, prop] of schemaProperties(skill)) {
    const t = primarySchemaType(prop)
    const val = obj[key]
    if (t === "boolean") {
      draft[key] = val === true
    } else if (val === undefined || val === null) {
      draft[key] = ""
    } else if (t === "array" || t === "object" || typeof val === "object") {
      draft[key] = JSON.stringify(val)
    } else {
      draft[key] = String(val)
    }
  }
  return draft
}

function formDraftToObject(
  skill: SkillSpecItem,
  draft: Record<string, string | boolean>,
  extraArgs: Record<string, unknown> = {},
): Record<string, unknown> {
  const req = schemaRequired(skill)
  const out: Record<string, unknown> = { ...extraArgs }
  for (const [key, prop] of schemaProperties(skill)) {
    const t = primarySchemaType(prop)
    const raw = draft[key]
    if (t === "boolean") {
      if (typeof raw === "boolean" && (raw || "default" in prop || req.has(key))) {
        out[key] = raw
      }
      continue
    }
    const text = typeof raw === "string" ? raw.trim() : ""
    if (text === "") {
      if (req.has(key)) throw new Error(`Field "${key}" is required.`)
      continue
    }
    if (prop.enum && prop.enum.length > 0) {
      const matched = prop.enum.find((v) => String(v) === text)
      out[key] = matched !== undefined ? matched : text
    } else if (t === "integer" || t === "number") {
      const num = Number(text)
      if (!Number.isFinite(num) || (t === "integer" && !Number.isInteger(num))) {
        throw new Error(`Field "${key}" must be a valid ${t}.`)
      }
      out[key] = num
    } else if (t === "array" || t === "object") {
      try {
        out[key] = JSON.parse(text)
      } catch {
        throw new Error(`Field "${key}" must be valid JSON ${t}.`)
      }
    } else {
      out[key] = text
    }
  }
  return out
}

export default function Skills({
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
  const { value: health, error: healthErr } = usePoll<SkillHealth>("/api/skills/health", 1000, active)
  const online = health?.ok === true
  const { value: catalog } = usePoll<SkillCatalogResponse>("/api/skills/catalog", 5000, active && online)
  const { value: state } = usePoll<SkillState>("/api/skills/state", 750, active && online)
  const [gripFeedback, setGripFeedback] = useState<SkillState["arm"]>()
  const [gripTarget, setGripTarget] = useState<number>()
  const nextGrip = useRef<number | undefined>(undefined)

  const [selectedName, setSelectedName] = useState("")
  const [initializedSkill, setInitializedSkill] = useState("")
  const [inputMode, setInputMode] = useState<"form" | "json">("form")
  const [formDraft, setFormDraft] = useState<Record<string, string | boolean>>({})
  const [extraArgs, setExtraArgs] = useState<Record<string, unknown>>({})
  const [argsText, setArgsText] = useState("{}")
  const [lastResult, setLastResult] = useState<SkillResponse>()
  const [target, setTarget] = useState<GraspTarget>()
  const [showCameras, setShowCameras] = useState(false)
  const command = useCommand()
  const stop = useCommand()
  const hasCameras =
    (capabilities.cameras && capabilities.cameras.length > 0) ||
    Object.keys(telemetry?.cameras ?? {}).length > 0

  const skills = catalog?.skills ?? []
  const gripper = skills.find((s) => {
    const required = schemaRequired(s)
    return s.name === "set_gripper" && required.size === 1 && required.has("open_frac")
  })
  const latestArm = gripFeedback && gripFeedback.monotonic_s > (state?.arm?.monotonic_s ?? 0)
    ? gripFeedback : state?.arm
  const measured = latestArm?.gripper_open_fraction
  const gripPercent = gripTarget ?? (measured == null ? undefined : Math.round(measured * 100))
  useEffect(() => {
    return () => { nextGrip.current = undefined }
  }, [active, online])
  const graspSkills = skills.filter(takesGraspTarget)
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
  const selected: SkillSpecItem | undefined =
    skills.find((s) => s.name === selectedName) ?? skills[0]
  const isReal = health?.backend === "real"
  const props = schemaProperties(selected)
  const required = schemaRequired(selected)
  const hasSchemaForm = props.length > 0

  function applySkillDefaults(skill: SkillSpecItem, region?: GraspTarget) {
    const defaults = buildDefaults(skill)
    if (takesGraspTarget(skill)) Object.assign(defaults, region)
    setArgsText(JSON.stringify(defaults, null, 2))
    setFormDraft(objectToFormDraft(skill, defaults))
    setExtraArgs({})
    setInitializedSkill(skill.name)
    command.setMessage(undefined)
  }

  useEffect(() => {
    if (selected && initializedSkill !== selected.name) {
      applySkillDefaults(selected)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected?.name])

  function selectSkill(skill: SkillSpecItem) {
    setSelectedName(skill.name)
    applySkillDefaults(skill, target)
  }

  function selectRegion(bbox_xyxy: Bbox) {
    if (!lastResult?.frameId) return
    const region = { frame_id: lastResult.frameId, bbox_xyxy }
    if (selected && takesGraspTarget(selected)) {
      if (inputMode === "json") {
        try {
          setArgsText(JSON.stringify({ ...parseJsonArgs(argsText), ...region }, null, 2))
        } catch {
          command.setMessage({ text: "Fix the JSON before selecting a region.", error: true })
          return
        }
      } else {
        setFormDraft({ ...formDraft, frame_id: region.frame_id, bbox_xyxy: JSON.stringify(bbox_xyxy) })
      }
      command.setMessage(undefined)
    }
    setTarget(region)
  }

  function switchMode(next: "form" | "json") {
    if (!selected || next === inputMode) return
    command.setMessage(undefined)
    if (next === "json") {
      try {
        const obj = formDraftToObject(selected, formDraft, extraArgs)
        setArgsText(JSON.stringify(obj, null, 2))
        setInputMode("json")
      } catch (err) {
        command.setMessage({
          text: err instanceof Error ? err.message : "Fix form errors before switching to JSON.",
          error: true,
        })
      }
    } else {
      try {
        const record = parseJsonArgs(argsText)
        const knownKeys = new Set(schemaProperties(selected).map(([k]) => k))
        const preserved: Record<string, unknown> = {}
        for (const [k, v] of Object.entries(record)) {
          if (!knownKeys.has(k)) preserved[k] = v
        }
        setExtraArgs(preserved)
        setFormDraft(objectToFormDraft(selected, record))
        setInputMode("form")
      } catch (err) {
        command.setMessage({
          text: err instanceof Error ? err.message : "Arguments must be valid JSON before switching to Form.",
          error: true,
        })
      }
    }
  }

  async function invokeSkill(skillName: string, args: Record<string, unknown>, access: string) {
    if (
      access === "mutate" &&
      skillName !== gripper?.name &&
      isReal &&
      !(await confirm({
        title: `Run ${skillName} on real robot`,
        description: "The robot may move. Verify workspace clearance and keep E-stop ready.",
        action: `Execute ${skillName}`,
      }))
    ) {
      return
    }
    stop.setMessage(undefined)
    const { image_jpeg_b64, ...result } = await json<Record<string, unknown>>("/api/skills/invoke", {
      values: { skill: skillName, arguments: args },
      timeoutMs: 120_000,
    })
    if (image_jpeg_b64 || skillName === "observe_scene" || access === "mutate") setTarget(undefined)
    if (skillName === gripper?.name) {
      setGripFeedback((result.state as SkillState | undefined)?.arm)
      if (result.ok === false) throw new Error(String(result.detail || result.reason))
    }
    setLastResult({
      text: JSON.stringify(result, null, 2),
      jpeg: typeof image_jpeg_b64 === "string" ? image_jpeg_b64 : undefined,
      frameId: typeof result.frame_id === "string" ? result.frame_id : undefined,
    })
  }

  function handleRunSelected() {
    if (!selected) return
    void command.run(async () => {
      let parsed: Record<string, unknown>
      if (hasSchemaForm && inputMode === "form") {
        parsed = formDraftToObject(selected, formDraft, extraArgs)
        setArgsText(JSON.stringify(parsed, null, 2))
      } else {
        parsed = parseJsonArgs(argsText)
      }
      await invokeSkill(selected.name, parsed, selected.access)
    })
  }

  function setGripper(percent: number) {
    if (!gripper) return
    setGripTarget(percent)
    // The skill server grants one motion at a time. Coalesce a drag to its latest value.
    nextGrip.current = percent
    void command.run(async () => {
      try {
        while (nextGrip.current !== undefined) {
          const value = nextGrip.current
          nextGrip.current = undefined
          await invokeSkill(gripper.name, { open_frac: value / 100 }, gripper.access)
        }
      } finally {
        nextGrip.current = undefined
        setGripTarget(undefined)
      }
    })
  }

  function handleStop() {
    nextGrip.current = undefined
    void stop.run(async () => {
      const res = await json<Record<string, unknown>>("/api/skills/stop", {
        values: { reason: "workspace_stop" },
      })
      stop.setMessage({ text: res.was_active === false ? "No active skill." : "Stop requested." })
    })
  }

  return (
    <div className="skills-page">
      <div className="skills-toolbar">
        <div className="row">
          <Status tone={online ? "ok" : skillStarting ? "warning" : healthErr ? "error" : "neutral"}>
            {online
              ? `Skill Server · ${health?.backend ?? "ready"}`
              : skillStarting
                ? "Starting Skill Server…"
                : "Skill Server offline"}
          </Status>
          {health?.gate && (
            <span className="meta-pill">
              Gate: {health.gate.busy ? `busy (${health.gate.active_skill})` : health.gate.state}
            </span>
          )}
        </div>
        <div className="row">
          {hasCameras && (
            <Button
              variant={showCameras ? "secondary" : "ghost"}
              size="sm"
              aria-pressed={showCameras}
              onClick={() => setShowCameras((v) => !v)}
            >
              <Video size={14} />Cameras
            </Button>
          )}
          {skills.some((s) => s.name === "go_ready") && (
            <Button
              variant="secondary"
              size="sm"
              disabled={!online || command.pending}
              onClick={() =>
                void command.run(() => invokeSkill("go_ready", { speed_scale: 0.6 }, "mutate"))
              }
            >
              <Home size={14} />Go Ready
            </Button>
          )}
          {skills.some((s) => s.name === "go_park") && (
            <Button
              variant="secondary"
              size="sm"
              disabled={!online || command.pending}
              onClick={() =>
                void command.run(() => invokeSkill("go_park", { speed_scale: 0.6 }, "mutate"))
              }
            >
              <ParkingCircle size={14} />Go Park
            </Button>
          )}
          <Button
            variant="destructive"
            className="dark:bg-destructive"
            size="sm"
            disabled={stop.pending || (!online && !command.pending)}
            onClick={handleStop}
          >
            <OctagonX size={14} />STOP
          </Button>
        </div>
      </div>

      <FormMessage message={stop.message} />
      {online && gripper && (
        <fieldset
          className="gripper-controls"
          aria-label="Gripper"
          disabled={stop.pending || (command.pending && gripTarget === undefined)}
        >
          <Label htmlFor="gripper-opening">Gripper</Label>
          <output htmlFor="gripper-opening">{gripPercent == null ? "--" : gripPercent + "%"}</output>
          <input
            id="gripper-opening"
            type="range"
            min={0}
            max={100}
            value={gripPercent ?? 0}
            onChange={(event) => setGripper(event.currentTarget.valueAsNumber)}
          />
          <div className="row">
            {(["Close", "Half", "Open"] as const).map((label, i) => (
              <Button key={label} size="sm" variant="secondary" onClick={() => setGripper(i * 50)}>
                {label}
              </Button>
            ))}
          </div>
        </fieldset>
      )}
      {showCameras && (
        <CameraPipStrip
          capabilities={capabilities}
          telemetry={telemetry}
          active={active && showCameras}
          onStartCameras={onStartCameras}
          cameraMessage={cameraMessage}
        />
      )}

      {!online && (
        <div className="inline-hint">
          <span>
            {skillStarting
              ? "Starting Skill Server… waiting for /api/skills/health."
              : busyWorkflow
                ? `Skill Server offline while "${busyWorkflow}" is active.`
                : <>Skill Server is offline on <code>/api/skills</code>.</>}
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
                    <Play size={12} />Start {opt.label}
                  </Button>
                ))
              ) : (
                <Button variant="secondary" size="sm" onClick={() => onStartSkillServer()}>
                  <Play size={12} />Start Skill Server
                </Button>
              ))}
            {openOperations && (
              <Button variant="ghost" size="sm" onClick={openOperations}>
                Operations <ArrowRight size={13} />
              </Button>
            )}
          </div>
        </div>
      )}
      {!online && <FormMessage message={skillServerMessage} />}

      {online && <FormMessage message={command.message} />}
      {online && (
        <div className="skills-grid">
          <section className="workspace-section panel-card" aria-label="Registered skills">
            <header className="section-heading">
              <h2>Skill catalog</h2>
              <span className="muted">{skills.length} skills</span>
            </header>
            <div className="section-body skill-list">
              {skills.map((skill) => (
                <button
                  key={skill.name}
                  type="button"
                  className="skill-item"
                  aria-pressed={selected?.name === skill.name}
                  onClick={() => selectSkill(skill)}
                >
                  <div className="skill-item-top">
                    <strong>{skill.name}</strong>
                    <span className="access-badge" data-access={skill.access}>
                      {skill.access}
                    </span>
                  </div>
                  <p className="muted">{skill.description}</p>
                </button>
              ))}
            </div>
          </section>

          <div className="workspace-column">
            {selected && (
              <section className="workspace-section panel-card" aria-label="Skill runner">
                <header className="section-heading">
                  <h2>{selected.name}</h2>
                  <div className="row">
                    {hasSchemaForm && (
                      <div className="mode-switch" role="group" aria-label="Argument editor mode">
                        <button
                          type="button"
                          aria-pressed={inputMode === "form"}
                          onClick={() => switchMode("form")}
                        >
                          Form
                        </button>
                        <button
                          type="button"
                          aria-pressed={inputMode === "json"}
                          onClick={() => switchMode("json")}
                        >
                          JSON
                        </button>
                      </div>
                    )}
                    <span className="access-badge" data-access={selected.access}>
                      {selected.access}
                    </span>
                  </div>
                </header>
                <div className="section-body field-form">
                  <p className="muted">{selected.description}</p>
                  {hasSchemaForm && inputMode === "form" ? (
                    <div className="skill-schema-grid">
                      {props.map(([key, prop]) => {
                        const t = primarySchemaType(prop)
                        const isReq = required.has(key)
                        const val = formDraft[key]
                        const isWide = t === "array" || t === "object"

                        if (t === "boolean") {
                          return (
                            <Label className="check-field" key={key}>
                              <Checkbox
                                checked={val === true}
                                onCheckedChange={(checked) =>
                                  setFormDraft((prev) => ({ ...prev, [key]: checked === true }))
                                }
                              />
                              <span>
                                {key}
                                {prop.description && <span className="field-hint"> · {prop.description}</span>}
                              </span>
                            </Label>
                          )
                        }

                        return (
                          <div className="field" key={key} data-wide={isWide ? "true" : undefined}>
                            <Label htmlFor={`skill-arg-${key}`}>
                              {key}
                              {isReq ? " *" : ""}
                            </Label>
                            {prop.enum && prop.enum.length > 0 ? (
                              <NativeSelect
                                id={`skill-arg-${key}`}
                                value={String(val ?? "")}
                                onChange={(e) =>
                                  setFormDraft({ ...formDraft, [key]: e.currentTarget.value })
                                }
                              >
                                {(!isReq || String(val ?? "") === "") && (
                                  <NativeSelectOption value="">
                                    {isReq ? `Select ${key}` : "Default"}
                                  </NativeSelectOption>
                                )}
                                {prop.enum.map((opt) => (
                                  <NativeSelectOption key={String(opt)} value={String(opt)}>
                                    {String(opt)}
                                  </NativeSelectOption>
                                ))}
                              </NativeSelect>
                            ) : (
                              <Input
                                id={`skill-arg-${key}`}
                                className={isWide ? "mono-textarea" : undefined}
                                type={t === "number" || t === "integer" ? "number" : "text"}
                                step={t === "integer" ? 1 : t === "number" ? "any" : undefined}
                                min={prop.minimum}
                                max={prop.maximum}
                                placeholder={
                                  prop.default !== undefined
                                    ? String(typeof prop.default === "object" ? JSON.stringify(prop.default) : prop.default)
                                    : isWide
                                      ? t === "array"
                                        ? "[...]"
                                        : "{...}"
                                      : undefined
                                }
                                value={String(val ?? "")}
                                onChange={(e) =>
                                  setFormDraft({ ...formDraft, [key]: e.currentTarget.value })
                                }
                              />
                            )}
                            {prop.description && <span className="field-hint">{prop.description}</span>}
                          </div>
                        )
                      })}
                    </div>
                  ) : (
                    <label className="field">
                      Arguments (JSON)
                      <Textarea
                        className="mono-textarea"
                        rows={6}
                        value={argsText}
                        onChange={(e) => setArgsText(e.currentTarget.value)}
                      />
                    </label>
                  )}
                  <div className="workflow-actions">
                    <Button
                      size="sm"
                      disabled={command.pending}
                      onClick={handleRunSelected}
                    >
                      <Play size={14} />Execute {selected.name}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={command.pending}
                      onClick={() => {
                        if (takesGraspTarget(selected)) setTarget(undefined)
                        applySkillDefaults(selected)
                      }}
                    >
                      <RefreshCw size={14} />Reset defaults
                    </Button>
                  </div>
                </div>
              </section>
            )}

            {lastResult && (
              <section className="workspace-section panel-card" aria-label="Last response">
                <header className="section-heading">
                  <h2>Last response</h2>
                </header>
                <div className="section-body grid gap-2">
                  {lastResult.jpeg && (
                    <SkillImage
                      key={lastResult.frameId}
                      jpeg={lastResult.jpeg}
                      bbox={target?.bbox_xyxy}
                      onSelect={lastResult.frameId && graspSkills.length ? selectRegion : undefined}
                    />
                  )}
                  {lastResult.jpeg && lastResult.frameId && graspSkills.length > 0 && (
                    <div className="row flex-wrap text-xs muted">
                      {target ? (
                        <>
                          <code>{JSON.stringify(target.bbox_xyxy)}</code>
                          {graspSkills.filter((skill) => skill !== selected).map((skill) => (
                            <Button key={skill.name} variant="ghost" size="sm" onClick={() => selectSkill(skill)}>
                              <ArrowRight size={13} />{skill.name}
                            </Button>
                          ))}
                        </>
                      ) : "Drag a box to fill the grasp arguments."}
                    </div>
                  )}
                  <pre className="log-view">{lastResult.text}</pre>
                </div>
              </section>
            )}

            {state && (
              <section className="workspace-section panel-card" aria-label="Live skill state">
                <header className="section-heading">
                  <h2>Live robot state</h2>
                </header>
                <div className="section-body">
                  <pre className="log-view">{JSON.stringify(state, null, 2)}</pre>
                </div>
              </section>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
