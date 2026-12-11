import { lazy, Suspense, useState } from "react"
import { PasswordSettings } from "@/components/account"
import { Status, useConfirm, WorkspaceLoading } from "@/components/feedback"
import { Overview } from "@/components/overview"
import { Button } from "@/components/ui/button"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { usePoll } from "@/lib/api"
import { useCatalog } from "@/lib/catalog"
import type { Telemetry, WorkspaceCapabilities } from "@/lib/contracts"

const Twin3D = lazy(() => import("@/components/twin-3d"))
const Viser3D = lazy(() => import("@/components/viser-3d"))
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

export default function Workspace({ capabilities }: { capabilities: WorkspaceCapabilities }) {
  const features = new Set(capabilities.features ?? ["collection", "operations", "signals"])
  const viewer3d = capabilities.viewer_3d ?? "none"
  const has3DView = viewer3d !== "none"
  const hasInference = features.has("inference")
  const hasSkills = features.has("skills")
  const hasOperations = features.has("operations")
  const hasSignals = features.has("signals")
  const hasLeader = features.has("leader_joints")

  const { value: telemetry, error } = usePoll<Telemetry>("/api/state", 500)
  const registry = useCatalog(hasOperations || features.has("collection") || hasInference)
  const { confirm, dialog } = useConfirm()
  const initialTab = resolveInitialTab(capabilities.default_tab)
  const [tab, setTab] = useState(initialTab)
  const [visited, setVisited] = useState(new Set([initialTab]))

  function navigate(next: string) {
    setTab(next)
    setVisited((current) => (current.has(next) ? current : new Set([...current, next])))
  }

  return (
    <Tabs className="workspace" value={tab} onValueChange={navigate}>
      <header className="topbar">
        <div className="topbar-inner">
          <span className="brand">{capabilities.title}</span>
          <TabsList className="primary-tabs" variant="line" aria-label="Workspace">
            <TabsTrigger value="collection">Collection</TabsTrigger>
            {has3DView && <TabsTrigger value="view3d">3D View</TabsTrigger>}
            {hasInference && <TabsTrigger value="inference">Inference</TabsTrigger>}
            {hasSkills && <TabsTrigger value="skills">Skills</TabsTrigger>}
            {hasOperations && <TabsTrigger value="operations">Operations</TabsTrigger>}
            {hasSignals && <TabsTrigger value="signals">Signals &amp; logs</TabsTrigger>}
          </TabsList>
          <div className="account">
            <Status tone={telemetry ? "ok" : error ? "error" : "neutral"} role="status">
              {telemetry ? (telemetry.robot_live ? "Live" : "Connected") : error ? "Disconnected" : "Connecting"}
            </Status>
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
          />
        </TabsContent>
        <Suspense fallback={<WorkspaceLoading pane />}>
          {has3DView && visited.has("view3d") && (
            <TabsContent value="view3d" forceMount>
              {viewer3d === "three_glb" ? (
                <Twin3D
                  capabilities={capabilities}
                  telemetry={telemetry}
                  active={tab === "view3d"}
                  confirm={confirm}
                />
              ) : (
                <Viser3D telemetry={telemetry} active={tab === "view3d"} />
              )}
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
              />
            </TabsContent>
          )}
          {hasSkills && visited.has("skills") && (
            <TabsContent value="skills" forceMount>
              <Skills active={tab === "skills"} confirm={confirm} />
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
