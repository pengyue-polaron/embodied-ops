import { useId, useState } from "react"
import { FormMessage, Status, WorkflowLog, type Confirm } from "@/components/feedback"
import { InferenceCameraPreview } from "@/components/inference-camera-preview"
import { Camera } from "@/components/overview"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { json, useCommand, usePoll } from "@/lib/api"
import { fieldOptions, type useCatalog } from "@/lib/catalog"
import {
  isCameraLive,
  isCameraOnline,
  type CameraDescriptor,
  type FormValues,
  type Telemetry,
  type WorkflowStatus,
  type WorkspaceCapabilities,
} from "@/lib/contracts"

const stateLabels: Record<string, string> = {
  idle: "Idle", running: "Running", stopping: "Stopping",
  succeeded: "Completed", failed: "Failed", stopped: "Stopped",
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
  const [task, setTask] = useState("")
  const [collectionInput, setCollectionInput] = useState<string>()
  const [weightsInput, setWeightsInput] = useState<string>()
  const [maxStepsInput, setMaxStepsInput] = useState<string>()
  const [replanInput, setReplanInput] = useState<string>()
  const [previousRun, setPreviousRun] = useState<string | null>(null)
  const [stopRequested, setStopRequested] = useState("")
  const taskId = useId()
  const replanId = useId()
  const collectionId = useId()
  const weightsId = useId()
  const maxStepsId = useId()
  const form = registry.catalog?.workflows.find(({ id }) => id === "inference")
  const collectionField = form?.fields.find(({ name }) => name === "collection")
  const weightsField = form?.fields.find(({ name }) => name === "weights")
  const taskField = form?.fields.find(({ name }) => name === "task")
  const replanField = form?.fields.find(({ name }) => name === "steps_per_chunk")
  const maxStepsField = form?.fields.find(({ name }) => name === "max_steps")
  const collection = collectionInput ?? String(collectionField?.default ?? "")
  const weightsOptions = weightsField ? fieldOptions(weightsField, { collection }) : []
  const desiredWeights = weightsInput ?? String(weightsField?.default ?? "")
  const weights = weightsOptions.find(({ value }) => value === desiredWeights) ?? weightsOptions[0]
  const tasks = taskField ? fieldOptions(taskField, { collection }) : []
  const selected = tasks.find(({ value }) => value === task)
  const taskRequired = taskField ? taskField.required !== false : false
  const replanSteps = replanInput ?? String(replanField?.default ?? "")
  const maxSteps = maxStepsInput ?? String(maxStepsField?.default ?? "")
  const validMaxSteps = maxSteps === "" || (/^[0-9]+$/.test(maxSteps) && Number.isSafeInteger(Number(maxSteps)) && Number(maxSteps) > 0)
  const ready = !!form && (!taskRequired || !!selected || task.trim() !== "") && (!weightsField || !!weights) && validMaxSteps
  const launchValues: FormValues = {}
  if (taskField && (selected || task.trim())) launchValues.task = task
  if (collectionField) launchValues.collection = collection
  if (weights) launchValues.weights = weights.value
  if (replanField) launchValues.steps_per_chunk = replanSteps
  if (maxStepsField && maxSteps) launchValues.max_steps = maxSteps
  const executionDescription = [
    weights?.label,
    maxStepsField ? (maxSteps ? `Up to ${Number(maxSteps)} action steps` : "No step limit") : "",
    replanField ? `Replan every ${replanSteps}` : "",
  ].filter(Boolean).join(" · ")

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

  function launch(workflow: "inference" | "reset", values: FormValues, motion?: { title: string; description: string }) {
    if (!canStart || !snapshot) return
    const runId = snapshot.run_id
    void start.run(async () => {
      if (motion && !(await confirm({ ...motion, action: motion.title }))) return
      stop.setMessage(undefined)
      await json("/api/start", { values: { workflow, values } })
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
              <>
                {collectionField && weightsField ? (
                  <div className="inference-fields-row" data-collection>
                    <div className="field">
                      <Label htmlFor={collectionId}>{collectionField.label}</Label>
                      <NativeSelect id={collectionId} value={collection} disabled={!canStart}
                        onChange={(event) => {
                          setCollectionInput(event.currentTarget.value)
                          setWeightsInput(undefined)
                          setTask("")
                        }}>
                        {collectionField.options?.map(({ value, label }) => (
                          <NativeSelectOption key={value} value={value}>{label ?? value}</NativeSelectOption>
                        ))}
                      </NativeSelect>
                    </div>
                    <div className="field">
                      <Label htmlFor={weightsId}>{weightsField.label}</Label>
                      <NativeSelect id={weightsId} value={weights?.value ?? ""} disabled={!canStart}
                        onChange={(event) => setWeightsInput(event.currentTarget.value)}>
                        {weightsOptions.map(({ value, label }) => (
                          <NativeSelectOption key={value} value={value}>{label ?? value}</NativeSelectOption>
                        ))}
                      </NativeSelect>
                    </div>
                  </div>
                ) : weightsField ? (
                  <div className="field">
                    <Label htmlFor={weightsId}>{weightsField.label}</Label>
                    <NativeSelect id={weightsId} value={weights?.value ?? ""} disabled={!canStart}
                      onChange={(event) => setWeightsInput(event.currentTarget.value)}>
                      {weightsOptions.map(({ value, label }) => (
                        <NativeSelectOption key={value} value={value}>{label ?? value}</NativeSelectOption>
                      ))}
                    </NativeSelect>
                  </div>
                ) : null}
                {taskField && (
                  <div className="field">
                    <Label htmlFor={taskId}>{taskField.label || "Task"}</Label>
                    <NativeSelect id={taskId} value={task} disabled={!canStart} onChange={(event) => setTask(event.currentTarget.value)}>
                      <NativeSelectOption value="">Select a task</NativeSelectOption>
                      {tasks.map(({ value, label }) => (
                        <NativeSelectOption key={value} value={value}>{(label || value).replace(/^((?:OOD · )?)Put the /, "$1")}</NativeSelectOption>
                      ))}
                    </NativeSelect>
                  </div>
                )}
                {(replanField || maxStepsField) && (
                  <div className="inference-fields-row">
                    {replanField && (
                      <div className="field">
                        <Label htmlFor={replanId}>{replanField.label}</Label>
                        <NativeSelect id={replanId} value={replanSteps} disabled={!canStart}
                          onChange={(event) => setReplanInput(event.currentTarget.value)}>
                          {replanField.options?.map(({ value, label }) => (
                            <NativeSelectOption key={value} value={value}>{label ?? value}</NativeSelectOption>
                          ))}
                        </NativeSelect>
                      </div>
                    )}
                    {maxStepsField && (
                      <div className="field">
                        <Label htmlFor={maxStepsId}>{maxStepsField.label}</Label>
                        <Input id={maxStepsId} type="number" inputMode="numeric" min={1} step={1}
                          value={maxSteps} placeholder="Unlimited" disabled={!canStart} aria-invalid={!validMaxSteps}
                          onChange={(event) => setMaxStepsInput(event.currentTarget.value)} />
                      </div>
                    )}
                  </div>
                )}
                {!validMaxSteps && <FormMessage message={{ text: "Enter a positive whole number of steps.", error: true }} />}
              </>
            )}
            <div className="workflow-actions">
              <Button variant="secondary" disabled={!canStart || !ready}
                onClick={() => launch("inference", { ...launchValues, mode: "dry-run" })}>Dry run</Button>
              <Button disabled={!canStart || !ready}
                onClick={() => launch("inference", { ...launchValues, mode: "run" }, {
                  title: "Start inference",
                  description: `Start policy inference on ${capabilities.title}. Clear the work area before running${selected?.label || task ? ` “${selected?.label ?? task}”` : ""}. ${executionDescription}`.trim(),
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
