import { useEffect, useId, useState, type FormEvent } from "react"
import { ArrowRight, Circle, RotateCcw, Save, Square } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { FormMessage, Status, type Confirm, type Tone } from "@/components/feedback"
import { CollectionSetup, Destination } from "@/components/task-picker"
import { json, useCommand, usePoll } from "@/lib/api"
import { fieldOptions, type useCatalog } from "@/lib/catalog"
import { inputGate, type CollectionStatus, type FormValues } from "@/lib/contracts"

const phases: Record<string, { label: string; tone?: Tone }> = {
  ready: { label: "Ready", tone: "ok" },
  preparing: { label: "Preparing to record" },
  recording: { label: "Recording", tone: "error" },
  saving: { label: "Saving" },
  review: { label: "Recording stopped" },
  discarding: { label: "Discarding" },
  resetting: { label: "Resetting" },
  stopping: { label: "Ending session" },
  stopped: { label: "Ended" },
  succeeded: { label: "Completed", tone: "ok" },
  completed: { label: "Completed", tone: "ok" },
  failed: { label: "Collection failed", tone: "error" },
}

const confirmations: Record<string, Parameters<Confirm>[0]> = {
  reset: { title: "Return to start position", description: "Arms will return to the collection start position.", action: "Reset" },
  discard: { title: "Discard this recording", description: "Discard this recording and reset the arm to the start position.", action: "Discard episode" },
  stop: { title: "End session", description: "End this collection and stop its active runner.", action: "End session" },
}

type ExportOverview = {
  pending: number
  latest: { task: string; state: "queued" | "exported" | "needs_review" | "failed" | "stationary"; detail?: string; stored_frames?: number } | null
}

const exportLabels: Record<NonNullable<ExportOverview["latest"]>["state"], { label: string; tone?: Tone }> = {
  queued: { label: "Export pending" },
  exported: { label: "Exported", tone: "ok" },
  needs_review: { label: "Needs review", tone: "warning" },
  failed: { label: "Export failed", tone: "error" },
  stationary: { label: "No movement detected" },
}

function recordingClock(seconds: number) {
  const elapsed = Math.floor(seconds)
  const fields = [Math.floor(elapsed / 3600), Math.floor(elapsed / 60) % 60, elapsed % 60]
  return (fields[0] ? fields : fields.slice(1)).map((field) => String(field).padStart(2, "0")).join(":")
}

export function Collection({
  status,
  enabled,
  useTaskPicker,
  registry,
  confirm,
  openOperations,
}: {
  status?: CollectionStatus
  enabled: boolean
  useTaskPicker: boolean
  registry: ReturnType<typeof useCatalog>
  confirm: Confirm
  openOperations: () => void
}) {
  const command = useCommand()
  const workflow = status?.available ? status : null
  const session = workflow?.workflow === "collect" ? workflow : null
  const { value: exports } = usePoll<ExportOverview>(
    "/api/collection/exports",
    2500,
    useTaskPicker && !workflow?.active,
  )
  const driver = workflow?.active && workflow.workflow === "driver" ? workflow : null
  const revision = workflow ? `${workflow.run_id}:${workflow.revision}` : null
  const [submitted, setSubmitted] = useState<string | null>(null)
  const [accepted, setAccepted] = useState("")
  const [selectedId, setSelectedId] = useState("")
  const [resetSetting, setResetSetting] = useState<{ runId: string; value: boolean }>()
  const actions = new Set(session?.input_actions.map(({ id }) => id))
  const runId = session?.run_id
  const reportedReset = actions.has("disable_reset_after_save") ? true : actions.has("enable_reset_after_save") ? false : null
  useEffect(() => {
    if (runId && reportedReset !== null) setResetSetting({ runId, value: reportedReset })
  }, [runId, reportedReset])
  const resetAfterSave = reportedReset ?? (resetSetting?.runId === runId && resetSetting?.value === true)
  const toggleAction = resetAfterSave ? "disable_reset_after_save" : "enable_reset_after_save"
  const allowed = enabled && !!session?.active && !!runId && session.state !== "stopping"
    && !command.pending && accepted !== inputGate(session)
  const progress = session?.progress ?? []
  const destination = progress.find(({ id }) => id === "destination")?.detail
  const episode = progress.find(({ id }) => id === "collection")
  const elapsed = progress.find(({ id }) => id === "capture")?.current
  const lastSaved = progress.find(({ id }) => id === "raw-saved")?.detail
  const lastExport = exports?.latest
  const activity = episode?.phase || progress.at(-1)?.phase
  const phase = session?.input_phase || (activity === "ready" ? "" : activity) || ""
  const display = session ? phases[session.state] || phases[phase] || { label: "Starting" } : null
  const saving = session?.input_phase === "recording"
  const primary = saving ? (actions.has("stop_recording") ? "stop_recording" : "save") : "start"
  const resetPending = session?.active && actions.has(toggleAction)
  const secondary = session?.active ? [
    { id: "save_without_reset", label: "Save and hold pose" },
    { id: "discard", label: "Discard episode", danger: true },
  ].filter(({ id }) => actions.has(id)) : []
  const starting = revision !== null && submitted === revision
  const occupied = workflow?.active && !session && !driver

  function send(action: string) {
    if (!allowed || !session || (action !== "stop" && !actions.has(action))) return
    void command.run(async () => {
      const prompt = action === "stop" && saving
        ? { ...confirmations.stop, description: "Save this recording before ending the session if you want to keep it." }
        : confirmations[action]
      if (prompt && !(await confirm(prompt))) return
      if (useTaskPicker) {
        await json("/api/action", { values: { action, run_id: session.run_id, revision: session.input_revision } })
      } else if (action === "stop") {
        await json("/api/stop", { values: { run_id: session.run_id } })
      } else {
        await json("/api/input", { values: { action, run_id: session.run_id, input_revision: session.input_revision } })
      }
      setAccepted(inputGate(session))
    })
  }

  return (
    <section className="collection-section" aria-label="Collection controls" data-active={session?.active ? "" : undefined}>
      {session?.active ? (
        <>
          <div className="capture-task">
            <p className="capture-label">Task Name</p>
            <p className="capture-task-name">{destination || session.name.replace(/^collect:/, "")}</p>
            <Destination collection={session.name.replace(/^collect:/, "")} />
          </div>
          <div className="capture-session">
            <div className="capture-status">
              {display && <Status role="status" tone={display.tone}>{display.label}</Status>}
              {episode?.current != null && <span>Episode {episode.current + 1}</span>}
              {saving && <span className="recording-clock" aria-label="Elapsed recording time">{recordingClock(elapsed ?? 0)}</span>}
            </div>
            {phase === "preparing" && <p className="muted">Hold still until recording starts.</p>}
            {lastSaved && (phase === "review" || phase === "ready") &&
              <p className="muted" aria-live="polite">{lastSaved}</p>}
            <div className="capture-controls">
              <div className="capture-actions" data-choice={phase === "review" ? "" : undefined}>
                {actions.has(primary) && (
                  <Button className="collection-primary" disabled={!allowed} onClick={() => send(primary)}>
                    {primary === "stop_recording" ? <Square /> : saving ? <Save /> : <Circle />}
                    {primary === "stop_recording" ? "Stop recording" : saving ? "Save episode" : "Record next episode"}
                  </Button>
                )}
                {actions.has("reset_after_stop") && <Button className="collection-primary" disabled={!allowed} onClick={() => send("reset_after_stop")}><RotateCcw />Reset arms</Button>}
                {actions.has("keep_pose_after_stop") && <Button variant="secondary" disabled={!allowed} onClick={() => send("keep_pose_after_stop")}>Keep current pose</Button>}
                {actions.has("reset") && <Button variant="secondary" disabled={!allowed} onClick={() => send("reset")}>Reset position</Button>}
              </div>
              <div className="collection-footer">
                <Button variant="ghost" className="danger" size="sm" disabled={!allowed} onClick={() => send("stop")}>End session</Button>
                {secondary.length > 0 && (
                  <details className="collection-more">
                    <summary>More actions</summary>
                    <div className="collection-extra">
                      {secondary.map(({ id, label, danger }) => (
                        <Button key={id} variant="secondary" size="sm" className={danger ? "danger" : ""}
                          disabled={!allowed} onClick={() => send(id)}>{label}</Button>
                      ))}
                    </div>
                  </details>
                )}
              </div>
            </div>
            {resetPending && <Label className="check-field">
              <Switch checked={resetAfterSave} disabled={!allowed || session.input_phase !== "ready"}
                onCheckedChange={() => send(toggleAction)} />
              Reset after saving
            </Label>}
          </div>
        </>
      ) : occupied ? (
        <div className="workflow-actions">
          <p className="muted">Another operation is running.</p>
          <Button variant="ghost" size="sm" onClick={openOperations}>View operations <ArrowRight /></Button>
        </div>
      ) : starting ? <p className="muted" role="status">Starting collection…</p> : (
        <>
          {useTaskPicker ? (
            <CollectionSetup
              disabled={!enabled || !workflow || driver?.state === "stopping"}
              driverRunId={driver?.run_id}
              registry={registry}
              confirm={confirm}
              selectedId={selectedId}
              onSelect={setSelectedId}
              onStarted={() => { setSubmitted(revision); command.setMessage(undefined) }}
            />
          ) : (
            <CatalogCollectionSetup
              disabled={!enabled || !workflow}
              registry={registry}
              confirm={confirm}
              onStarted={() => { setSubmitted(revision); command.setMessage(undefined) }}
            />
          )}
          {workflow && !enabled && <p className="muted">Read-only mode.</p>}
          {!workflow && <p className="muted">The operation service is unavailable.</p>}
          {session?.state === "failed" && (
            <div className="collection-failed">
              <Status role="status" tone="error">Collection failed</Status>
              <Button variant="ghost" size="sm" onClick={openOperations}>View error <ArrowRight /></Button>
            </div>
          )}
          {lastExport && (
            <div className="capture-status" aria-live="polite">
              <Status tone={exportLabels[lastExport.state].tone}>{exportLabels[lastExport.state].label}</Status>
              <span>{lastExport.task}</span>
              {lastExport.detail && <span>{lastExport.detail}</span>}
              {(exports?.pending ?? 0) > 1 && <span>{exports?.pending} pending</span>}
            </div>
          )}
        </>
      )}
      {progress.some(({ id }) => id !== "destination" && id !== "raw-saved") && session?.active && (
        <details className="progress-details">
          <summary>Collection progress</summary>
          <dl className="progress-list">{progress.filter(({ id }) => id !== "destination" && id !== "raw-saved").map(({ id, label, current, total, detail, phase }) => (
            <div key={id}><dt>{label}</dt><dd>{[
              current === null ? "" : total === null ? current : `${current} / ${total}`,
              detail || phase,
            ].filter((value) => value !== "").join(" · ")}</dd></div>
          ))}</dl>
        </details>
      )}
      <FormMessage message={command.message} />
    </section>
  )
}

function CatalogCollectionSetup({
  disabled,
  registry,
  confirm,
  onStarted,
}: {
  disabled: boolean
  registry: ReturnType<typeof useCatalog>
  confirm: Confirm
  onStarted: () => void
}) {
  const command = useCommand()
  const form = registry.catalog?.workflows.find(({ id }) => id === "collect")
  const configField = form?.fields.find(({ name }) => name === "config")
  const experimentField = form?.fields.find(({ name }) => name === "experiment")
  const taskField = form?.fields.find(({ name }) => name === "task")

  const configValue = String(configField?.default ?? configField?.options?.[0]?.value ?? "")
  const [experiment, setExperiment] = useState("")
  const [task, setTask] = useState("")
  const expId = useId()
  const taskId = useId()
  const expListId = `${expId}-list`
  const taskListId = `${taskId}-list`

  const expOptions = experimentField ? fieldOptions(experimentField, { config: configValue }) : []
  const taskOptions = taskField ? fieldOptions(taskField, { config: configValue }) : []
  const ready = !!form && experiment.trim() !== "" && task.trim() !== "" && (!configField || configValue !== "")

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (disabled || command.pending || !ready) return
    const values: FormValues = {
      experiment: experiment.trim(),
      task: task.trim(),
    }
    if (configField) values.config = configValue
    void command.run(async () => {
      if (!(await confirm({
        title: "Start collection",
        description: `Start recording into “${experiment.trim()}” for task “${task.trim()}”. Clear the work area before continuing.`,
        action: "Start collection",
      }))) return
      await json("/api/start", { values: { workflow: "collect", values } })
      onStarted()
    })
  }

  return (
    <form className="catalog-collect-form" onSubmit={submit}>
      <div className="field">
        <Label htmlFor={expId}>{experimentField?.label || "Experiment"}</Label>
        <Input
          id={expId}
          value={experiment}
          disabled={disabled || command.pending || !form}
          placeholder={experimentField?.placeholder || "experiment_v1"}
          list={expOptions.length > 0 ? expListId : undefined}
          onChange={(event) => setExperiment(event.currentTarget.value)}
        />
        {expOptions.length > 0 && (
          <datalist id={expListId}>
            {expOptions.map(({ value, label }) => (
              <option key={value} value={value} label={label} />
            ))}
          </datalist>
        )}
      </div>
      <div className="field">
        <Label htmlFor={taskId}>{taskField?.label || "Task prompt"}</Label>
        <Input
          id={taskId}
          value={task}
          disabled={disabled || command.pending || !form}
          placeholder={taskField?.placeholder || "Enter or select a task prompt"}
          list={taskOptions.length > 0 ? taskListId : undefined}
          onChange={(event) => setTask(event.currentTarget.value)}
        />
        {taskOptions.length > 0 && (
          <datalist id={taskListId}>
            {taskOptions.map(({ value, label }) => (
              <option key={value} value={value} label={label} />
            ))}
          </datalist>
        )}
      </div>
      <div className="capture-actions">
        <Button type="submit" className="collection-primary" disabled={disabled || command.pending || !ready}>
          <Circle />Start collection
        </Button>
      </div>
      <FormMessage message={command.message} />
      {registry.error && <FormMessage message={{ text: registry.error, error: true }} />}
    </form>
  )
}
