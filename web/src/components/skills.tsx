import { useState } from "react"
import { ArrowRight, Home, OctagonX, ParkingCircle, Play, RefreshCw, Video } from "lucide-react"
import { CameraPipStrip } from "@/components/camera-pip"
import { FormMessage, Status, type Confirm } from "@/components/feedback"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { json, useCommand, usePoll } from "@/lib/api"
import type { SkillCatalogResponse, SkillSpecItem, Telemetry, WorkspaceCapabilities } from "@/lib/contracts"

type SkillHealth = {
  ok: boolean
  online?: boolean
  robot_id?: string
  backend?: string
  live?: boolean
  gate?: { state: string; busy: boolean; active_skill: string | null }
  error?: string
}

export default function Skills({
  capabilities,
  telemetry,
  active,
  confirm,
  openOperations,
}: {
  capabilities: WorkspaceCapabilities
  telemetry: Telemetry | null
  active: boolean
  confirm: Confirm
  openOperations?: () => void
}) {
  const { value: health, error: healthErr } = usePoll<SkillHealth>("/api/skills/health", 1000, active)
  const online = health?.ok === true
  const { value: catalog } = usePoll<SkillCatalogResponse>("/api/skills/catalog", 5000, active && online)
  const { value: state } = usePoll<Record<string, unknown>>("/api/skills/state", 750, active && online)

  const [selectedName, setSelectedName] = useState("")
  const [argsText, setArgsText] = useState("{}")
  const [lastResult, setLastResult] = useState<string>("")
  const [showCameras, setShowCameras] = useState(false)
  const command = useCommand()
  const hasCameras =
    (capabilities.cameras && capabilities.cameras.length > 0) ||
    Object.keys(telemetry?.cameras ?? {}).length > 0

  const skills = catalog?.skills ?? []
  const selected: SkillSpecItem | undefined =
    skills.find((s) => s.name === selectedName) ?? skills[0]
  const isReal = health?.backend === "real"

  function selectSkill(skill: SkillSpecItem) {
    setSelectedName(skill.name)
    const props = (skill.input_schema?.properties ?? {}) as Record<
      string,
      { default?: unknown }
    >
    const defaults: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(props)) {
      if (v && "default" in v && v.default !== undefined) defaults[k] = v.default
    }
    setArgsText(JSON.stringify(defaults, null, 2))
  }

  async function invokeSkill(skillName: string, args: Record<string, unknown>, access: string) {
    if (
      access === "mutate" &&
      isReal &&
      !(await confirm({
        title: `Run ${skillName} on real robot`,
        description: "The robot may move. Verify workspace clearance and keep E-stop ready.",
        action: `Execute ${skillName}`,
      }))
    ) {
      return
    }
    const res = await json<Record<string, unknown>>("/api/skills/invoke", {
      values: { skill: skillName, arguments: args },
      timeoutMs: 30000,
    })
    setLastResult(JSON.stringify(res, null, 2))
  }

  function handleRunSelected() {
    if (!selected) return
    void command.run(async () => {
      let parsed: Record<string, unknown>
      try {
        parsed = JSON.parse(argsText || "{}")
      } catch {
        throw new Error("Arguments must be valid JSON.")
      }
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error("Arguments must be a JSON object.")
      }
      await invokeSkill(selected.name, parsed, selected.access)
    })
  }

  function handleStop() {
    void command.run(async () => {
      const res = await json<Record<string, unknown>>("/api/skills/stop", {
        values: { reason: "workspace_stop" },
      })
      setLastResult(JSON.stringify(res, null, 2))
    })
  }

  return (
    <div className="skills-page">
      <div className="skills-toolbar">
        <div className="row">
          <Status tone={online ? "ok" : healthErr ? "error" : "neutral"}>
            {online
              ? `Skill Server · ${health?.backend ?? "ready"}`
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
            size="sm"
            disabled={!online || command.pending}
            onClick={handleStop}
          >
            <OctagonX size={14} />STOP
          </Button>
        </div>
      </div>

      {showCameras && (
        <CameraPipStrip
          capabilities={capabilities}
          telemetry={telemetry}
          active={active && showCameras}
        />
      )}

      {!online && (
        <div className="inline-hint">
          <span>
            Skill Server is offline on <code>/api/skills</code>. Start <code>just skill-server</code> or launch control in Operations.
          </span>
          {openOperations && (
            <Button variant="secondary" size="sm" onClick={openOperations}>
              Operations <ArrowRight size={13} />
            </Button>
          )}
        </div>
      )}

      {online && (
        <div className="skills-grid">
          <section className="workspace-section" aria-label="Registered skills">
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
              <section className="workspace-section" aria-label="Skill runner">
                <header className="section-heading">
                  <h2>{selected.name}</h2>
                  <span className="access-badge" data-access={selected.access}>
                    {selected.access}
                  </span>
                </header>
                <div className="section-body field-form">
                  <p className="muted">{selected.description}</p>
                  <label className="field">
                    Arguments (JSON)
                    <Textarea
                      className="mono-textarea"
                      rows={6}
                      value={argsText}
                      onChange={(e) => setArgsText(e.currentTarget.value)}
                    />
                  </label>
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
                      onClick={() => selectSkill(selected)}
                    >
                      <RefreshCw size={14} />Reset defaults
                    </Button>
                  </div>
                  <FormMessage message={command.message} />
                </div>
              </section>
            )}

            {lastResult && (
              <section className="workspace-section" aria-label="Last response">
                <header className="section-heading">
                  <h2>Last response</h2>
                </header>
                <pre className="log-view">{lastResult}</pre>
              </section>
            )}

            {state && (
              <section className="workspace-section" aria-label="Live skill state">
                <header className="section-heading">
                  <h2>Live robot state</h2>
                </header>
                <pre className="log-view">{JSON.stringify(state, null, 2)}</pre>
              </section>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
