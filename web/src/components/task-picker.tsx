import { ChevronDown, Circle, Plus } from "lucide-react"
import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react"
import { FormMessage, type Confirm } from "@/components/feedback"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { errorMessage, json, useCommand } from "@/lib/api"
import type { useCatalog } from "@/lib/catalog"

const TASKS_PATH = "/api/collection/tasks"
const DRIVER_HANDOFF_TIMEOUT_MS = 50000

type Task = { id: string; name: string; collection: string; prompt: string }
type TaskLibrary = { tasks: Task[] }
type Registration = TaskLibrary & { task_id: string }

export function Destination({ collection, prompt }: { collection: string; prompt?: string }) {
  return (
    <dl className="collection-destination">
      <div><dt>Collection</dt><dd>{collection}</dd></div>
      {prompt && <div><dt>Prompt</dt><dd>{prompt}</dd></div>}
    </dl>
  )
}

export function CollectionSetup({ disabled, driverRunId, registry, selectedId, onSelect, confirm, onStarted }: {
  disabled: boolean
  driverRunId?: string
  registry: ReturnType<typeof useCatalog>
  selectedId: string
  onSelect: (id: string) => void
  confirm: Confirm
  onStarted: () => void
}) {
  const command = useCommand()
  const [library, setLibrary] = useState<TaskLibrary | null>(null)
  const [loadError, setLoadError] = useState("")
  const [reload, setReload] = useState(0)
  const [draft, setDraft] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const [highlight, setHighlight] = useState(-1)
  const inputId = useId()
  const listId = useId()
  const input = useRef<HTMLInputElement>(null)

  const config = registry.catalog?.workflows.find(({ id }) => id === "collect")?.fields
    .find(({ name }) => name === "config")?.default
  const tasks = library?.tasks ?? []
  const selected = tasks.find(({ id }) => id === selectedId)
  const name = draft ?? selected?.name ?? ""
  const typedName = name.trim()
  const query = typedName.toLowerCase()
  const matches = draft === null ? tasks : tasks.filter(({ name }) => name.toLowerCase().includes(query))
  const exact = draft === null ? [] : matches.filter(({ name }) => name === typedName)
  const showList = open && matches.length > 0
  const creating = !selected && (!tasks.length || (!!typedName && exact.length === 0))
  const busy = disabled || command.pending
  const canSelectExact = exact.length === 1
  const canStart = !!selected && typeof config === "string"
  const actionDisabled = !library || busy || (creating ? !typedName : !canSelectExact && !canStart)
  const showCreateOption = creating && !!typedName && !busy
  const options = matches.length + Number(showCreateOption)

  useEffect(() => {
    const controller = new AbortController()
    setLoadError("")
    void json<TaskLibrary>(TASKS_PATH, { signal: controller.signal })
      .then((result) => { if (!controller.signal.aborted) setLibrary(result) })
      .catch((error) => { if (!controller.signal.aborted) setLoadError(errorMessage(error)) })
    return () => controller.abort()
  }, [reload])

  useEffect(() => {
    if (highlight < 0 || !showList) return
    document.getElementById(`${listId}-${highlight}`)?.scrollIntoView({ block: "nearest" })
  }, [highlight, listId, showList])

  function selectTask(task: Task) {
    onSelect(task.id)
    setDraft(null)
    setOpen(false)
    setHighlight(-1)
    command.setMessage(undefined)
  }

  function navigate(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return
    if (event.key === "Escape" && open) {
      setOpen(false)
      setHighlight(-1)
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (matches.length === 0) return
      event.preventDefault()
      setOpen(true)
      const step = event.key === "ArrowDown" ? 1 : -1
      setHighlight((index) => index < 0 && step < 0 ? options - 1 : (index + step + options) % options)
    } else if (event.key === "Enter" && showList && highlight >= 0) {
      event.preventDefault()
      const task = matches[highlight]
      if (task) selectTask(task)
      else if (showCreateOption) createTask()
    }
  }

  function createTask() {
    if (busy || !creating || !typedName) return
    setOpen(false)
    void command.run(async () => {
      const result = await json<Registration>(TASKS_PATH, { values: { task_name: typedName } })
      setLibrary(result)
      const task = result.tasks.find(({ id }) => id === result.task_id)
      if (task) selectTask(task)
    })
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (actionDisabled) return
    setOpen(false)
    if (creating) {
      createTask()
      return
    }
    if (!selected) {
      if (exact.length === 1) selectTask(exact[0])
      return
    }
    void command.run(async () => {
      if (!(await confirm({
        title: "Start collection",
        description: "The robot will prepare for collection, then recording starts. Clear the work area before continuing.",
        action: "Start collection",
      }))) return
      await json("/api/start", {
        values: {
          workflow: "collect",
          values: {
            config,
            task_id: selected.id,
            ...(driverRunId && { driver_run_id: driverRunId }),
          },
        },
        timeoutMs: DRIVER_HANDOFF_TIMEOUT_MS,
      })
      onStarted()
    })
  }

  if (loadError) return <div className="task-form">
    <FormMessage message={{ text: loadError, error: true }} />
    <Button variant="secondary" size="sm" onClick={() => setReload((value) => value + 1)}>Retry</Button>
  </div>

  return (
    <form className="task-form" onSubmit={submit}>
      <div className="task-field">
        <Label htmlFor={inputId}>Task Name</Label>
        <div className="task-picker">
          <Input
            id={inputId} ref={input} role="combobox" autoComplete="off"
            value={name} disabled={!library || command.pending}
            placeholder={!library ? "Loading tasks…" : tasks.length ? "Find or name a task" : "Enter a task name"}
            aria-autocomplete="list" aria-expanded={showList}
            aria-controls={showList ? listId : undefined}
            aria-activedescendant={showList && highlight >= 0 ? `${listId}-${highlight}` : undefined}
            onFocus={() => setOpen(true)}
            onBlur={() => { setOpen(false); setHighlight(-1) }}
            onKeyDown={navigate}
            onChange={(event) => {
              setDraft(event.currentTarget.value)
              onSelect("")
              setOpen(true)
              setHighlight(-1)
              command.setMessage(undefined)
            }}
          />
          {matches.length > 0 && <Button type="button" variant="ghost" size="icon-sm" className="task-list-toggle"
            aria-label={showList ? "Hide existing tasks" : "Show existing tasks"} tabIndex={-1} disabled={command.pending}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => {
              if (showList) setOpen(false)
              else {
                input.current?.focus()
                setOpen(true)
              }
              setHighlight(-1)
            }}><ChevronDown /></Button>}
          {showList && <ul id={listId} role="listbox" aria-label="Existing tasks" className="task-list">
            {matches.map((task, index) => (
              <li id={`${listId}-${index}`} key={task.id} role="option"
                aria-selected={highlight >= 0 ? index === highlight : task.id === selectedId}
                onMouseDown={(event) => event.preventDefault()} onClick={() => selectTask(task)}>
                <span>{task.name}</span>
                {matches.some((item) => item.id !== task.id && item.name === task.name) && <small>{task.collection}</small>}
              </li>
            ))}
            {showCreateOption && (
              <li id={`${listId}-${matches.length}`} role="option" aria-selected={highlight === matches.length}
                onMouseDown={(event) => event.preventDefault()} onClick={createTask}>
                <span className="task-create-option"><Plus size={14} /> Create “{typedName}”</span>
              </li>
            )}
          </ul>}
        </div>
      </div>
      {selected && <Destination collection={selected.collection} prompt={selected.prompt} />}
      {exact.length > 1 && <p className="muted">Choose a collection from the matching tasks.</p>}
      <div className="capture-session">
        <div className="capture-actions">
          <Button type="submit" className="collection-primary" disabled={actionDisabled}>
            {creating ? <Plus /> : <Circle />}
            {creating ? "Create task" : !selected && exact.length === 1 ? "Select task" : "Start collection"}
          </Button>
        </div>
        <FormMessage message={command.message} />
        {registry.error && <FormMessage message={{ text: registry.error, error: true }} />}
      </div>
    </form>
  )
}
