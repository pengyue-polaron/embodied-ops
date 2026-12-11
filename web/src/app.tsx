import { lazy, Suspense, useEffect, useRef, useState } from "react"
import { Moon, Square, Sun } from "lucide-react"
import { PasswordSettings } from "@/components/account"
import { Status, useConfirm, WorkspaceLoading } from "@/components/feedback"
import { Overview } from "@/components/overview"
import { Button } from "@/components/ui/button"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { json, useCommand, usePoll } from "@/lib/api"
import { useCatalog } from "@/lib/catalog"
import {
  normalizeWorkflow,
  type ArmPresence,
  type StatusGroup,
  type StatusTone,
  type Telemetry,
  type WorkspaceCapabilities,
} from "@/lib/contracts"
import { useTheme } from "@/lib/theme"

const Twin3D = lazy(() => import("@/components/twin-3d"))
const Skills = lazy(() => import("@/components/skills"))
const Signals = lazy(() => import("@/components/signals"))
const Inference = lazy(() => import("@/components/inference"))
const Operations = lazy(() =>
  import("@/components/operations").then(({ Operations }) => ({ default: Operations })),
)

function resolveInitialTab(defaultTab?: string): string {
  if (!defaultTab || defaultTab === "overview") return "collection"
  if (defaultTab === "twin") return "view3d"
  return defaultTab
}

function shortGroupLabel(label: string): string {
  const lower = label.toLowerCase()
  if (lower.includes("left")) return "Left"
  if (lower.includes("right")) return "Right"
  if (lower.includes("leader")) return "Leader"
  if (lower.includes("follower")) return "A1"
  if (lower.includes("skill")) return "Skill"
  if (lower.includes("clearance")) return "Clearance"
  return label
}

function groupSummaryTone(group: StatusGroup): StatusTone {
  if (group.badges.some((b) => b.tone === "error")) return "error"
  if (group.badges.some((b) => b.tone === "warning")) return "warning"
  if (group.badges.some((b) => b.tone === "ok")) return "ok"
  return "neutral"
}

type ExportOverview = {
  pending: number
  latest: {
    task?: string | null
    state: "queued" | "exported" | "needs_review" | "failed" | "stationary"
    detail?: string | null
    stored_frames?: number | null
  } | null
}

function TopbarStatus({
  telemetry,
  error,
  pollDevices,
  exports,
}: {
  telemetry: Telemetry | null
  error?: string
  pollDevices: boolean
  exports?: ExportOverview | null
}) {
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)
  const { value: presence } = usePoll<ArmPresence>("/api/devices", 2000, pollDevices && open)

  useEffect(() => {
    if (!open) return
    function onDocClick(event: MouseEvent) {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) {
        setOpen(false)
      }
    }
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false)
    }
    document.addEventListener("mousedown", onDocClick)
    document.addEventListener("keydown", onKey)
    return () => {
      document.removeEventListener("mousedown", onDocClick)
      document.removeEventListener("keydown", onKey)
    }
  }, [open])

  if (!telemetry) {
    return (
      <Status tone={error ? "error" : "neutral"} role="status">
        {error ? "Disconnected" : "Connecting"}
      </Status>
    )
  }

  const rawGroups: StatusGroup[] = telemetry.status_groups ?? []
  const fullGroups: StatusGroup[] = rawGroups.map((group) => {
    if (!presence) return group
    const key = group.label.toLowerCase().includes("leader")
      ? "leader"
      : group.label.toLowerCase().includes("follower")
        ? "follower"
        : null
    if (!key || !(key in presence)) return group
    const usb = presence[key]
    return {
      label: group.label,
      badges: [
        {
          text: usb === true ? "USB OK" : usb === false ? "USB missing" : "USB ?",
          tone: usb ? "ok" : "neutral",
        },
        ...group.badges,
      ],
    }
  })

  // Show compact inline dots for key subsystems; hide Clearance unless collision
  const chipGroups = fullGroups.filter((group) => {
    if (group.label.toLowerCase().includes("clearance")) {
      return groupSummaryTone(group) === "error"
    }
    return true
  })

  const pendingExports = exports?.pending ?? 0
  const latestExport = exports?.latest ?? null
  const exportAlertTone: StatusTone | null =
    pendingExports > 0
      ? "warning"
      : latestExport?.state === "failed"
        ? "error"
        : latestExport?.state === "needs_review"
          ? "warning"
          : null
  const exportChipLabel =
    pendingExports > 0
      ? `Export (${pendingExports})`
      : latestExport?.state === "failed"
        ? "Export err"
        : latestExport?.state === "needs_review"
          ? "Export review"
          : null

  return (
    <div className="system-status-wrap" ref={wrapRef}>
      <button
        type="button"
        className="system-status-trigger"
        aria-expanded={open}
        aria-haspopup="dialog"
        title="System status details"
        onClick={() => setOpen((v) => !v)}
      >
        {chipGroups.length > 0 ? (
          chipGroups.map((group) => {
            const tone = groupSummaryTone(group)
            return (
              <span className="system-dot-item" data-tone={tone} key={group.label}>
                <span className="system-dot" data-tone={tone} aria-hidden="true" />
                {shortGroupLabel(group.label)}
              </span>
            )
          })
        ) : (
          <span className="system-dot-item" data-tone="ok">
            <span className="system-dot" data-tone="ok" aria-hidden="true" />
            {telemetry.robot_live ? "Live" : "Connected"}
          </span>
        )}
        {exportChipLabel && exportAlertTone && (
          <span className="system-dot-item" data-tone={exportAlertTone}>
            <span className="system-dot" data-tone={exportAlertTone} aria-hidden="true" />
            {exportChipLabel}
          </span>
        )}
      </button>

      {open && (
        <div className="system-status-popover" role="dialog" aria-label="System status">
          <div className="system-status-row">
            <dt>Link</dt>
            <div className="system-status-badges">
              <Status tone="ok">{telemetry.robot_live ? "Live telemetry" : "Connected"}</Status>
            </div>
          </div>
          {fullGroups.map((group) => (
            <div className="system-status-row" key={group.label}>
              <dt>{group.label}</dt>
              <div className="system-status-badges">
                {group.badges.map((badge, idx) => (
                  <Status key={idx} tone={badge.tone ?? "neutral"}>
                    {badge.text}
                  </Status>
                ))}
              </div>
            </div>
          ))}
          {(pendingExports > 0 || latestExport) && (
            <div className="system-status-row">
              <dt>Export</dt>
              <div className="system-status-badges">
                {pendingExports > 0 ? (
                  <Status tone="warning">{pendingExports} pending</Status>
                ) : latestExport ? (
                  <Status
                    tone={
                      latestExport.state === "exported"
                        ? "ok"
                        : latestExport.state === "failed"
                          ? "error"
                          : latestExport.state === "needs_review"
                            ? "warning"
                            : "neutral"
                    }
                    title={latestExport.detail || undefined}
                  >
                    {[
                      latestExport.state === "exported"
                        ? "Exported"
                        : latestExport.state === "failed"
                          ? "Failed"
                          : latestExport.state === "needs_review"
                            ? "Needs review"
                            : latestExport.state === "stationary"
                              ? "Stationary"
                              : "Queued",
                      latestExport.task,
                      latestExport.stored_frames != null
                        ? `${latestExport.stored_frames.toLocaleString()} frames`
                        : null,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </Status>
                ) : null}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export default function Workspace({ capabilities }: { capabilities: WorkspaceCapabilities }) {
  const features = new Set(capabilities.features ?? ["collection", "operations", "signals"])
  const has3DView = capabilities.viewer_3d === "three_glb"
  const hasInference = features.has("inference")
  const hasSkills = features.has("skills")
  const hasOperations = features.has("operations")
  const hasSignals = features.has("signals")
  const hasLeader = features.has("leader_joints")
  const hasDevicesEndpoint = features.has("devices")
  const hasExports = features.has("collection_exports")

  const { value: telemetry, error } = usePoll<Telemetry>("/api/state", 500)
  const wf = normalizeWorkflow(telemetry?.workflow)
  const activeRun = wf?.available && wf.active ? wf : null
  const { value: exportOverview } = usePoll<ExportOverview>("/api/collection/exports", 3000, hasExports && !activeRun)
  const registry = useCatalog(
    hasOperations || features.has("collection") || hasInference || hasSkills || has3DView,
  )
  const { confirm, dialog } = useConfirm()
  const { theme, toggleTheme } = useTheme()
  const stopCmd = useCommand()
  const cameraCmd = useCommand()
  const skillServerCmd = useCommand()
  const [cameraSubmitted, setCameraSubmitted] = useState("")
  const [skillServerSubmitted, setSkillServerSubmitted] = useState("")
  const initialTab = resolveInitialTab(capabilities.default_tab)
  const [tab, setTab] = useState(initialTab)
  const [visited, setVisited] = useState(new Set([initialTab]))

  const controlEnabled = telemetry?.control_enabled ?? capabilities.control_enabled ?? true
  const startCameraAction = registry.catalog?.camera_controls.find(({ values }) => values.action === "start")
  const skillServerWorkflow = registry.catalog?.workflows.find(({ id }) => id === "skill-server")
  const skillServerBackendField = skillServerWorkflow?.fields.find(({ name }) => name === "backend")
  const skillServerBackends = (skillServerBackendField?.options ?? []).map((opt) => ({
    value: opt.value,
    label: opt.label ?? opt.value,
  }))
  const wfAvail = wf?.available ? wf : null
  const runKey = wfAvail ? `${wfAvail.run_id}:${wfAvail.revision}` : ""
  const canStartCameras =
    controlEnabled === true &&
    !!startCameraAction &&
    !!wfAvail &&
    !wfAvail.active &&
    !cameraCmd.pending &&
    runKey !== cameraSubmitted
  const canStartSkillServer =
    controlEnabled === true &&
    !!skillServerWorkflow &&
    !!wfAvail &&
    !wfAvail.active &&
    !skillServerCmd.pending &&
    runKey !== skillServerSubmitted

  function triggerStartCameras() {
    if (!canStartCameras || !startCameraAction) return
    void cameraCmd.run(async () => {
      if (
        startCameraAction.confirm &&
        !(await confirm({
          title: startCameraAction.label || "Start cameras",
          description: startCameraAction.confirm,
          action: startCameraAction.label || "Start cameras",
        }))
      )
        return
      await json("/api/start", {
        values: { workflow: startCameraAction.workflow, values: startCameraAction.values },
      })
      setCameraSubmitted(runKey)
    })
  }

  function triggerStartSkillServer(backend?: string) {
    if (!canStartSkillServer || !skillServerWorkflow) return
    const chosen =
      backend ??
      (typeof skillServerBackendField?.default === "string" ? skillServerBackendField.default : undefined) ??
      skillServerBackends[0]?.value
    void skillServerCmd.run(async () => {
      if (
        chosen === "real" &&
        !(await confirm({
          title: "Start real Skill Server",
          description:
            "This connects to real robot hardware and enables motion skills. Confirm the workspace is clear?",
          action: "Start real",
        }))
      )
        return
      await json("/api/start", {
        values: {
          workflow: skillServerWorkflow.id,
          values: chosen ? { backend: chosen } : {},
        },
      })
      setSkillServerSubmitted(runKey)
    })
  }

  function navigate(next: string) {
    setTab(next)
    setVisited((current) => (current.has(next) ? current : new Set([...current, next])))
  }

  function jumpToActiveWorkflow() {
    if (!activeRun) return
    if (activeRun.workflow === "collect") navigate("collection")
    else if (activeRun.workflow === "inference" && hasInference) navigate("inference")
    else if (activeRun.workflow === "skill-server" && hasSkills) navigate("skills")
    else if (hasOperations) navigate("operations")
  }

  function stopActiveRun() {
    if (!activeRun || !controlEnabled || stopCmd.pending || activeRun.state === "stopping") return
    const runId = activeRun.run_id
    const label = activeRun.name || activeRun.workflow
    void stopCmd.run(async () => {
      if (
        !(await confirm({
          title: `Stop ${label}`,
          description: "Stop the currently running operation and release robot control.",
          action: "Stop operation",
        }))
      )
        return
      await json("/api/stop", { values: { run_id: runId } })
    })
  }

  return (
    <Tabs className="workspace" value={tab} onValueChange={navigate}>
      <header className="topbar">
        <div className="topbar-inner">
          <span className="brand">{capabilities.title}</span>
          <TabsList className="primary-tabs" aria-label="Workspace">
            <TabsTrigger value="collection">Collection</TabsTrigger>
            {has3DView && <TabsTrigger value="view3d">3D View</TabsTrigger>}
            {hasInference && <TabsTrigger value="inference">Inference</TabsTrigger>}
            {hasSkills && <TabsTrigger value="skills">Skills</TabsTrigger>}
            {hasOperations && <TabsTrigger value="operations">Operations</TabsTrigger>}
            {hasSignals && <TabsTrigger value="signals">Signals &amp; logs</TabsTrigger>}
          </TabsList>
          <div className="account">
            {activeRun && (
              <div className="active-run-pill" role="status">
                <button
                  type="button"
                  className="active-run-link"
                  title="Jump to active workflow"
                  onClick={jumpToActiveWorkflow}
                >
                  <span className="active-run-dot" aria-hidden="true" />
                  <span>{activeRun.workflow}</span>
                </button>
                {controlEnabled && (
                  <button
                    type="button"
                    className="active-run-stop"
                    disabled={stopCmd.pending || activeRun.state === "stopping"}
                    onClick={stopActiveRun}
                  >
                    <Square size={9} fill="currentColor" aria-hidden="true" />
                    {activeRun.state === "stopping" ? "Stopping" : "Stop"}
                  </button>
                )}
              </div>
            )}
            <TopbarStatus
              telemetry={telemetry}
              error={error}
              pollDevices={hasDevicesEndpoint}
              exports={exportOverview}
            />
            <button
              type="button"
              className="theme-toggle-btn"
              aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
              title={theme === "dark" ? "Light mode" : "Dark mode"}
              onClick={toggleTheme}
            >
              {theme === "dark" ? <Sun size={14} /> : <Moon size={14} />}
            </button>
            {capabilities.auth_enabled && (
              <>
                <PasswordSettings />
                <form action="/logout" method="post">
                  <Button variant="ghost" size="sm" type="submit">Sign out</Button>
                </form>
              </>
            )}
          </div>
        </div>
      </header>
      <main className="workspace-main">
        <TabsContent value="collection" forceMount>
          <Overview
            capabilities={capabilities}
            telemetry={telemetry}
            active={tab === "collection"}
            registry={registry}
            confirm={confirm}
            openOperations={() => navigate("operations")}
            onStartCameras={canStartCameras ? triggerStartCameras : undefined}
            cameraMessage={cameraCmd.message}
          />
        </TabsContent>
        <Suspense fallback={<WorkspaceLoading pane />}>
          {has3DView && visited.has("view3d") && (
            <TabsContent value="view3d" forceMount>
              <Twin3D
                capabilities={capabilities}
                telemetry={telemetry}
                active={tab === "view3d"}
                confirm={confirm}
                openOperations={() => navigate("operations")}
                onStartCameras={canStartCameras ? triggerStartCameras : undefined}
                cameraMessage={cameraCmd.message}
                skillServerBackends={skillServerBackends}
                onStartSkillServer={canStartSkillServer ? triggerStartSkillServer : undefined}
                skillServerMessage={skillServerCmd.message}
              />
            </TabsContent>
          )}
          {hasInference && visited.has("inference") && (
            <TabsContent value="inference" forceMount>
              <Inference
                capabilities={capabilities}
                active={tab === "inference"}
                telemetry={telemetry}
                confirm={confirm}
                registry={registry}
                onStartCameras={canStartCameras ? triggerStartCameras : undefined}
                cameraMessage={cameraCmd.message}
              />
            </TabsContent>
          )}
          {hasSkills && visited.has("skills") && (
            <TabsContent value="skills" forceMount>
              <Skills
                capabilities={capabilities}
                telemetry={telemetry}
                active={tab === "skills"}
                confirm={confirm}
                openOperations={() => navigate("operations")}
                onStartCameras={canStartCameras ? triggerStartCameras : undefined}
                cameraMessage={cameraCmd.message}
                skillServerBackends={skillServerBackends}
                onStartSkillServer={canStartSkillServer ? triggerStartSkillServer : undefined}
                skillServerMessage={skillServerCmd.message}
              />
            </TabsContent>
          )}
          {hasOperations && visited.has("operations") && (
            <TabsContent value="operations" forceMount>
              <Operations
                active={tab === "operations"}
                confirm={confirm}
                registry={registry}
                hasLeader={hasLeader}
                telemetry={telemetry}
              />
            </TabsContent>
          )}
          {hasSignals && visited.has("signals") && (
            <TabsContent value="signals" forceMount>
              <Signals telemetry={telemetry} active={tab === "signals"} />
            </TabsContent>
          )}
        </Suspense>
      </main>
      {dialog}
    </Tabs>
  )
}
