import { useId, useState } from "react"
import { FormMessage, Status, WorkflowLog, type Confirm } from "@/components/feedback"
import { InferenceCameraPreview } from "@/components/inference-camera-preview"
import { Camera } from "@/components/overview"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { json, useCommand, usePoll } from "@/lib/api"
import { fieldOptions, type useCatalog } from "@/lib/catalog"
import {
  isCameraLive,
  isCameraOnline,
  type CameraDescriptor,
  type FieldValue,
  type FormValues,
  type Telemetry,
  type WorkflowField,
  type WorkflowStatus,
  type WorkspaceCapabilities,
} from "@/lib/contracts"

const stateLabels: Record<string, string> = {
  idle: "Idle", running: "Running", stopping: "Stopping",
  succeeded: "Completed", failed: "Failed", stopped: "Stopped",
}

function defaultFieldValue(field: WorkflowField, current: FormValues): FieldValue {
  if (field.type === "checkbox") return field.default === true
  if (typeof field.default === "string" && field.default !== "") return field.default
  if (field.type === "select" && field.required !== false) {
    const opts = fieldOptions(field, current)
    if (opts.length > 0 && field.name !== "task") return opts[0].value
  }
  return ""
}

function resolveInferenceValues(fields: WorkflowField[], overrides: FormValues): FormValues {
  const out: FormValues = {}
  for (const field of fields) {
    if (field.name in overrides) {
      out[field.name] = overrides[field.name]
    } else {
      out[field.name] = defaultFieldValue(field, out)
    }
    if (field.type === "select") {
      const opts = fieldOptions(field, out)
      const val = String(out[field.name] ?? "")
      if (val !== "" && !opts.some(({ value }) => value === val)) {
        out[field.name] = field.name === "task" || field.required === false ? "" : (opts[0]?.value ?? "")
      }
    }
  }
  return out
}

export default function Inference({ capabilities, active, telemetry, confirm, registry }: {
  capabilities: WorkspaceCapabilities
  active: boolean
  telemetry: Telemetry | null
  confirm: Confirm
  registry: ReturnType<typeof useCatalog>
}) {
  const features = new Set(capabilities.features ?? [])
  const hasFramingPreview = features.has("inference_framing")
  const { value: snapshot, error } = usePoll<WorkflowStatus>("/api/status", 500, active)
  const start = useCommand()
  const stop = useCommand()
  const [overrides, setOverrides] = useState<FormValues>({})
  const [previousRun, setPreviousRun] = useState<string | null>(null)
  const [stopRequested, setStopRequested] = useState("")

  const form = registry.catalog?.workflows.find(({ id }) => id === "inference")
  const fields = (form?.fields ?? []).filter(({ name }) => name !== "mode")
  const values = resolveInferenceValues(fields, overrides)

  const invalidNumber = fields.some((field) => {
    if (field.type !== "number" && field.name !== "max_steps") return false
    const raw = String(values[field.name] ?? "").trim()
    return raw !== "" && (!/^[0-9]+$/.test(raw) || !Number.isSafeInteger(Number(raw)) || Number(raw) <= 0)
  })
  const missingRequired = fields.some((field) => {
    if (field.required === false || field.type === "checkbox") return false
    return String(values[field.name] ?? "").trim() === ""
  })
  const ready = !!form && !missingRequired && !invalidNumber

  const launchValues: FormValues = {}
  for (const field of fields) {
    const val = values[field.name]
    if (typeof val === "boolean") {
      launchValues[field.name] = val
    } else if (typeof val === "string" && val.trim() !== "") {
      launchValues[field.name] = val.trim()
    }
  }

  const resetForm = registry.catalog?.workflows.find(({ id }) => id === "reset")
  const resetValues: FormValues | null = resetForm
    ? Object.fromEntries(
        resetForm.fields
          .map((field) => [field.name, field.default ?? field.options?.[0]?.value])
          .filter(([, value]) => typeof value === "string" || typeof value === "boolean"),
      )
    : null
  const canReset = !!resetForm && resetValues !== null && Object.keys(resetValues).length > 0

  const owned = snapshot && ["inference", "reset"].includes(snapshot.workflow) ? snapshot : null
  const waiting = previousRun !== null && previousRun === snapshot?.run_id
  const controlEnabled = snapshot ? snapshot.control_enabled !== false : false
  const canStart = controlEnabled && !snapshot?.active && !waiting && !start.pending && !stop.pending
  const canStop = owned?.active && controlEnabled && owned.state !== "stopping"
    && owned.run_id !== stopRequested && !stop.pending
  const phase = owned?.progress.find(({ id }) => id === "inference")?.phase
  const progress = owned?.progress.find(({ id }) => id === "inference-steps")
    ?? owned?.progress.find(({ id }) => id === "inference")
  const total = progress?.total ?? undefined
  const completed = progress?.current ?? 0
  const unit = progress?.id === "inference-steps" ? "steps" : "chunks"
  const showProgress = owned?.workflow === "inference" && (owned.active || !!progress)
  const log = owned?.logs.join("\n")
  const state = error ? "Unavailable" : !snapshot ? "Connecting" : !controlEnabled ? "Read only"
    : snapshot.active && !owned ? "Busy" : waiting ? "Starting"
    : owned ? stateLabels[owned.state] ?? owned.state : "Idle"

  const cameraList: CameraDescriptor[] =
    capabilities.cameras && capabilities.cameras.length > 0
      ? capabilities.cameras
      : Object.keys(telemetry?.cameras ?? {}).map((id) => ({ id, label: id }))

  function updateField(name: string, next: FieldValue) {
    setOverrides((prev) => {
      const updated: FormValues = { ...prev, [name]: next }
      for (const dependent of fields) {
        if (dependent.depends_on === name) delete updated[dependent.name]
      }
      return updated
    })
  }

  function launch(workflow: "inference" | "reset", payload: FormValues, motion?: { title: string; description: string }) {
    if (!canStart || !snapshot) return
    const runId = snapshot.run_id
    void start.run(async () => {
      if (motion && !(await confirm({ ...motion, action: motion.title }))) return
      stop.setMessage(undefined)
      await json("/api/start", { values: { workflow, values: payload } })
      setPreviousRun(runId)
    })
  }

  function stopRun() {
    if (!canStop || !owned) return
    const runId = owned.run_id
    void stop.run(async () => {
      start.setMessage(undefined)
      await json("/api/stop", { values: { run_id: runId } })
      setStopRequested(runId)
    })
  }

  return (
    <div className="operations-grid">
      <div className="workspace-column">
        <section className="workspace-section" aria-label="Inference controls">
          <div className="field-form">
            {registry.error && <Button variant="secondary" size="sm" onClick={registry.retry}>Reload configuration</Button>}
            {registry.catalog && !form && <p className="muted">No inference workflow configured.</p>}
            {form && (
              <div className="inference-schema-grid">
                {fields.map((field) => (
                  <InferenceField
                    key={field.name}
                    field={field}
                    values={values}
                    disabled={!canStart}
                    onChange={(val) => updateField(field.name, val)}
                  />
                ))}
              </div>
            )}
            {invalidNumber && <FormMessage message={{ text: "Enter a positive whole number.", error: true }} />}
            <div className="workflow-actions">
              <Button variant="secondary" disabled={!canStart || !ready}
                onClick={() => launch("inference", { ...launchValues, mode: "dry-run" })}>Dry run</Button>
              <Button disabled={!canStart || !ready}
                onClick={() => launch("inference", { ...launchValues, mode: "run" }, {
                  title: "Start inference",
                  description: `Start policy inference on ${capabilities.title}. Clear the work area before continuing.`,
                })}>Start inference</Button>
              <Button variant="destructive" disabled={!canStop} onClick={stopRun}>Stop</Button>
              {canReset && (
                <Button variant="outline" disabled={!canStart}
                  onClick={() => resetValues && launch("reset", resetValues, {
                    title: `Reset ${capabilities.title}`,
                    description: `${capabilities.title} will move to its configured start pose. Clear the work area before continuing.`,
                  })}>Reset</Button>
              )}
              <Status role="status" tone={error || owned?.state === "failed" ? "error" : owned?.active ? "ok" : "neutral"}>
                {state}
              </Status>
            </div>
            {showProgress && (
              <div className="inference-progress">
                <div className="inference-progress-label">
                  <span>{owned?.active ? (owned.state === "stopping" ? "Stopping" : phase || "Starting")
                    : (progress?.label || "Progress")}</span>
                  {progress && <span>{completed}{total === undefined ? "" : ` / ${total}`} {unit}</span>}
                </div>
                {(total !== undefined || owned?.active) &&
                  <progress aria-label="Inference progress" value={total === undefined ? undefined : completed} max={total} />}
              </div>
            )}
            <FormMessage message={error ? { text: error, error: true } : stop.message ?? start.message} />
          </div>
        </section>
        {(log || (snapshot?.active && !owned)) && (
          <section className="workspace-section activity" aria-label="Inference activity">
            <header className="section-heading"><h2>Operation log</h2></header>
            <div className="section-body field-form">
              {snapshot?.name && <p>{snapshot.name}</p>}
              {log && <WorkflowLog log={log} />}
            </div>
          </section>
        )}
      </div>
      {hasFramingPreview ? (
        <InferenceCameraPreview active={active} telemetry={telemetry} />
      ) : (
        <section className="workspace-section" aria-label="Camera views">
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
    </div>
  )
}

function InferenceField({
  field,
  values,
  disabled,
  onChange,
}: {
  field: WorkflowField
  values: FormValues
  disabled: boolean
  onChange: (value: FieldValue) => void
}) {
  const id = useId()
  const value = values[field.name] ?? ""
  const options = fieldOptions(field, values)
  const isNumeric = field.type === "number" || field.name === "max_steps"

  if (field.type === "checkbox") {
    return (
      <Label className="check-field">
        <Checkbox checked={value === true} disabled={disabled} onCheckedChange={(next) => onChange(next === true)} />
        {field.label}
      </Label>
    )
  }

  return (
    <div className="field">
      <Label htmlFor={id}>{field.label}</Label>
      {field.type === "select" ? (
        <NativeSelect
          id={id}
          value={String(value)}
          disabled={disabled}
          onChange={(event) => onChange(event.currentTarget.value)}
        >
          {(field.name === "task" || field.required === false || !options.some(({ value: v }) => v === String(value))) && (
            <NativeSelectOption value="">Select {field.label.toLowerCase()}</NativeSelectOption>
          )}
          {options.map(({ value: optVal, label }) => (
            <NativeSelectOption key={optVal} value={optVal}>
              {(label || optVal).replace(/^((?:OOD · )?)Put the /, "$1")}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      ) : (
        <Input
          id={id}
          type={isNumeric ? "number" : "text"}
          inputMode={isNumeric ? "numeric" : undefined}
          min={isNumeric ? 1 : undefined}
          step={isNumeric ? 1 : undefined}
          value={String(value)}
          placeholder={field.placeholder || (isNumeric ? "Unlimited" : undefined)}
          disabled={disabled}
          onChange={(event) => onChange(event.currentTarget.value)}
        />
      )}
    </div>
  )
}
