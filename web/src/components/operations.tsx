import { lazy, Suspense, useId, useState, type FormEvent } from "react"
import {
  Activity,
  Camera,
  ChevronRight,
  Cpu,
  Database,
  Download,
  Gamepad2,
  ListChecks,
  Play,
  RotateCcw,
  ScanLine,
  Terminal,
  VideoOff,
  type LucideIcon,
} from "lucide-react"
import { FormMessage, Status, WorkflowLog, type Confirm } from "@/components/feedback"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { json, useCommand, usePoll } from "@/lib/api"
import { fieldOptions, type useCatalog } from "@/lib/catalog"
import {
  inputGate,
  type FieldValue,
  type FormValues,
  type Telemetry,
  type WorkflowField,
  type WorkflowForm,
  type WorkflowStatus,
} from "@/lib/contracts"

const LeaderJoints = lazy(() => import("@/components/leader-joints"))

type Request = { path: string; values: object; description?: string; title: string }

const iconByWorkflow: Record<string, LucideIcon> = {
  hardware: ScanLine,
  reset: RotateCcw,
  teleop: Gamepad2,
  collect: Play,
  "skill-server": Cpu,
  "control-real": Cpu,
  "dataset-doctor": Database,
  "export-v21": Download,
  evaluate: Activity,
  batch: ListChecks,
}

const motionWorkflows = new Set(["reset", "teleop", "collect", "control-real", "evaluate", "batch"])

const stateLabels: Record<string, string> = {
  idle: "Idle",
  running: "Running",
  stopping: "Stopping",
  waiting_for_input: "Waiting for input",
  succeeded: "Completed",
  failed: "Failed",
  stopped: "Stopped",
}

const fieldLabels: Record<string, string> = {
  config: "Configuration",
  pose: "Target pose",
  model: "Model",
  task: "Task",
  experiment: "Experiment name",
  scene_note: "Scene notes",
  resume: "Resume from last attempt",
}

export function Operations({
  active,
  confirm,
  registry,
  hasLeader = false,
  telemetry = null,
}: {
  active: boolean
  confirm: Confirm
  registry: ReturnType<typeof useCatalog>
  hasLeader?: boolean
  telemetry?: Telemetry | null
}) {
  const [showLeader, setShowLeader] = useState(false)
  const { catalog, error: catalogError, retry } = registry
  const { value: snapshot, error } = usePoll<WorkflowStatus>("/api/status", 750, active)
  const [selection, setSelection] = useState("")
  const [accepted, setAccepted] = useState("")
  const command = useCommand()
  const controlEnabled = snapshot ? snapshot.control_enabled !== false : false
  const enabled = controlEnabled && !command.pending
  const startKey = snapshot ? `start:${snapshot.run_id}` : ""
  const running = snapshot?.active && snapshot.state !== "stopping" ? snapshot : null
  const workflows = catalog?.workflows ?? []
  const form = workflows.find(({ id }) => id === selection)

  function run(request: Request, key: string) {
    if (!enabled || accepted === key) return
    void command.run(async () => {
      if (
        request.description &&
        !(await confirm({
          title: request.title,
          description: request.description,
          action: request.title,
        }))
      )
        return
      await json(request.path, { values: request.values })
      setAccepted(key)
    })
  }

  const unavailable = !enabled || !!snapshot?.active || accepted === startKey
  const log = snapshot?.logs?.join("\n") ?? ""

  return (
    <div className="operations-grid">
      <div className="workspace-column">
        <section className="workspace-section panel-card" aria-label="Workflows">
          <header className="section-heading">
            <h2>Workflows</h2>
          </header>
          <div className="section-body field-form">
            <div className="tool-list">
              {workflows.map((wf) => {
                const Icon = iconByWorkflow[wf.id] ?? Terminal
                return (
                  <Button
                    key={wf.id}
                    variant="ghost"
                    aria-pressed={wf.id === selection}
                    onClick={() => setSelection(selection === wf.id ? "" : wf.id)}
                  >
                    <Icon />
                    {wf.label}
                    <ChevronRight className="tool-arrow" />
                  </Button>
                )
              })}
            </div>
            {catalogError && (
              <Button variant="secondary" size="sm" onClick={retry}>
                Reload workflows
              </Button>
            )}
            {!catalog && !catalogError && <p className="muted">Loading workflows…</p>}
            {form && (
              <WorkflowFields
                key={form.id}
                form={form}
                disabled={unavailable}
                onSubmit={(values) => {
                  const moves =
                    motionWorkflows.has(form.id) ||
                    (form.id === "skill-server" && values.backend === "real")
                  run(
                    {
                      path: "/api/start",
                      title: form.label,
                      values: { workflow: form.id, values },
                      description:
                        form.confirm ||
                        (moves
                          ? "The robot may move. Clear the work area before continuing."
                          : undefined),
                    },
                    startKey,
                  )
                }}
              />
            )}
          </div>
        </section>
        {catalog && catalog.camera_controls.length > 0 && (
          <section className="workspace-section panel-card" aria-label="Cameras">
            <header className="section-heading">
              <h2>Cameras</h2>
            </header>
            <div className="section-body workflow-actions">
              {catalog.camera_controls.map(({ label, workflow, values, confirm: confirmMsg }) => {
                const stopping = values.action === "stop"
                const title = label || (stopping ? "Stop cameras" : "Start cameras")
                return (
                  <Button
                    key={title}
                    variant="secondary"
                    size="sm"
                    disabled={unavailable}
                    onClick={() =>
                      run(
                        {
                          path: "/api/start",
                          title,
                          values: { workflow, values },
                          description:
                            confirmMsg ||
                            (stopping ? "Stop the persistent camera service." : undefined),
                        },
                        startKey,
                      )
                    }
                  >
                    {stopping ? <VideoOff /> : <Camera />}
                    {title}
                  </Button>
                )
              })}
            </div>
          </section>
        )}
        {hasLeader && (
          <details
            className="workspace-section preview-diagnostics"
            onToggle={(event) => setShowLeader(event.currentTarget.open)}
          >
            <summary>Leader joints</summary>
            {showLeader && (
              <div className="section-body">
                <Suspense fallback={<p className="muted">Loading leader joints…</p>}>
                  <LeaderJoints telemetry={telemetry} />
                </Suspense>
              </div>
            )}
          </details>
        )}
      </div>
      <section className="workspace-section activity panel-card" aria-label="Activity">
        <header className="section-heading">
          <h2>Activity</h2>
          <Status
            tone={
              error || snapshot?.state === "failed"
                ? "error"
                : snapshot?.active
                  ? "ok"
                  : "neutral"
            }
          >
            {snapshot
              ? stateLabels[snapshot.state] ?? snapshot.state
              : error
                ? "Unavailable"
                : "Connecting"}
          </Status>
        </header>
        <div className="section-body field-form">
          {(snapshot?.status_line || snapshot?.name) && (
            <p>{snapshot.status_line || snapshot.name}</p>
          )}
          {running && (
            <div className="workflow-actions">
              {running.input_actions.map(({ id, label, tone }) => (
                <Button
                  variant={tone === "primary" ? "default" : "secondary"}
                  className={tone === "danger" ? "danger" : ""}
                  key={id}
                  size="sm"
                  disabled={!enabled || accepted === inputGate(running)}
                  onClick={() =>
                    run(
                      {
                        path: "/api/input",
                        title: label,
                        description: tone === "danger" ? `Run ${label}?` : undefined,
                        values: {
                          action: id,
                          run_id: running.run_id,
                          input_revision: running.input_revision,
                        },
                      },
                      inputGate(running),
                    )
                  }
                >
                  {label}
                </Button>
              ))}
              <Button
                variant="secondary"
                className="danger"
                size="sm"
                disabled={!enabled || accepted === `stop:${running.run_id}`}
                onClick={() =>
                  run(
                    {
                      path: "/api/stop",
                      title: "Stop operation",
                      description: "Stop the current operation and the services it started.",
                      values: { run_id: running.run_id },
                    },
                    `stop:${running.run_id}`,
                  )
                }
              >
                Stop operation
              </Button>
            </div>
          )}
          <FormMessage message={error ? { text: error, error: true } : command.message} />
          {log && (
            <details
              className="progress-details"
              open={snapshot?.active || snapshot?.state === "failed" || undefined}
            >
              <summary>Operation log</summary>
              <WorkflowLog log={log} />
            </details>
          )}
        </div>
      </section>
    </div>
  )
}

function initialFieldValue(field: WorkflowField): FieldValue {
  if (field.type === "checkbox") return field.default === true
  return typeof field.default === "string" ? field.default : ""
}

function selectValues(fields: WorkflowField[], values: FormValues) {
  for (const field of fields) {
    if (
      field.type === "select" &&
      !fieldOptions(field, values).some(({ value }) => value === values[field.name])
    ) {
      values[field.name] = ""
    }
  }
  return values
}

function WorkflowFields({
  form,
  disabled,
  onSubmit,
}: {
  form: WorkflowForm
  disabled: boolean
  onSubmit: (values: FormValues) => void
}) {
  const [values, setValues] = useState<FormValues>(() =>
    selectValues(
      form.fields,
      Object.fromEntries(form.fields.map((field) => [field.name, initialFieldValue(field)])),
    ),
  )

  function submit(event: FormEvent) {
    event.preventDefault()
    if (disabled) return
    const payload: FormValues = {}
    for (const { name, required } of form.fields) {
      const raw = values[name]
      const value = typeof raw === "string" ? raw.trim() : raw
      if (typeof value === "boolean" || value || required) payload[name] = value
    }
    onSubmit(payload)
  }

  return (
    <form className="field-form tool-form" onSubmit={submit}>
      {form.fields
        .filter(
          (field) =>
            !(
              field.type === "select" &&
              field.options?.length === 1 &&
              !field.depends_on &&
              values[field.name] === field.options[0].value
            ),
        )
        .map((field) => (
          <WorkflowControl
            key={field.name}
            field={field}
            values={values}
            onChange={(value) =>
              setValues((current) => selectValues(form.fields, { ...current, [field.name]: value }))
            }
          />
        ))}
      <Button type="submit" disabled={disabled}>
        {form.submit_label || `Run ${form.label}`}
      </Button>
    </form>
  )
}

function WorkflowControl({
  field,
  values,
  onChange,
}: {
  field: WorkflowField
  values: FormValues
  onChange: (value: FieldValue) => void
}) {
  const { name, type, required, placeholder } = field
  const label = fieldLabels[name] ?? field.label
  const value = values[name]
  const options = fieldOptions(field, values)
  const id = useId()
  const listId = `${id}-options`
  if (type === "checkbox") {
    return (
      <Label className="check-field">
        <Checkbox
          checked={value === true}
          onCheckedChange={(next) => onChange(next === true)}
        />
        {label}
      </Label>
    )
  }
  return (
    <div className="field">
      <Label htmlFor={id}>{label}</Label>
      {type === "select" ? (
        <NativeSelect
          id={id}
          name={name}
          required={required}
          value={String(value)}
          onChange={(event) => onChange(event.currentTarget.value)}
        >
          {!options.some(({ value }) => value === "") && (
            <NativeSelectOption value="">Select an option</NativeSelectOption>
          )}
          {options.map(({ value, label }) => (
            <NativeSelectOption key={value} value={value}>
              {label || value}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      ) : (
        <Input
          id={id}
          name={name}
          required={required}
          placeholder={placeholder}
          value={String(value)}
          onChange={(event) => onChange(event.currentTarget.value)}
          list={type === "combobox" ? listId : undefined}
        />
      )}
      {type === "combobox" && (
        <datalist id={listId}>
          {options.map(({ value, label }) => (
            <option key={value} value={value} label={label} />
          ))}
        </datalist>
      )}
    </div>
  )
}
