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
const Skills = lazy(() => import("@/components/skills"))
const Signals = lazy(() => import("@/components/signals"))
const Inference = lazy(() => import("@/components/inference"))
const LeaderJoints = lazy(() => import("@/components/leader-joints"))
const Operations = lazy(() =>
  import("@/components/operations").then(({ Operations }) => ({ default: Operations })),
)

export default function Workspace({ capabilities }: { capabilities: WorkspaceCapabilities }) {
  const features = new Set(capabilities.features ?? ["operations", "signals"])
  const hasCollection = features.has("collection")
  const hasTwin3D = capabilities.viewer_3d === "three_glb" || features.has("twin_3d")
  const hasSkills = features.has("skills")
  const hasLeader = features.has("leader_joints")
  const hasInference = features.has("inference")
  const hasOperations = features.has("operations")
  const hasSignals = features.has("signals")

  const { value: telemetry, error } = usePoll<Telemetry>("/api/state", 500)
  const registry = useCatalog(hasOperations || hasCollection || hasInference)
  const { confirm, dialog } = useConfirm()
  const initialTab = capabilities.default_tab || "overview"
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
          <div className="brand-group">
            <span className="brand">{capabilities.title}</span>
            {capabilities.subtitle && <span className="brand-badge">{capabilities.subtitle}</span>}
          </div>
          <TabsList className="primary-tabs" variant="line" aria-label="Workspace">
            <TabsTrigger value="overview">{hasCollection ? "Collection" : "Overview"}</TabsTrigger>
            {hasTwin3D && <TabsTrigger value="twin">3D Twin &amp; IK</TabsTrigger>}
            {hasSkills && <TabsTrigger value="skills">Skills</TabsTrigger>}
            {hasLeader && <TabsTrigger value="leader">Leader joints</TabsTrigger>}
            {hasInference && <TabsTrigger value="inference">Inference</TabsTrigger>}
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
        <TabsContent value="overview" forceMount>
          <Overview
            capabilities={capabilities}
            telemetry={telemetry}
            active={tab === "overview"}
            registry={registry}
            confirm={confirm}
            openOperations={() => navigate("operations")}
            openTwin={hasTwin3D ? () => navigate("twin") : undefined}
          />
        </TabsContent>
        <Suspense fallback={<WorkspaceLoading pane />}>
          {hasTwin3D && visited.has("twin") && (
            <TabsContent value="twin" forceMount>
              <Twin3D
                capabilities={capabilities}
                telemetry={telemetry}
                active={tab === "twin"}
                confirm={confirm}
              />
            </TabsContent>
          )}
          {hasSkills && visited.has("skills") && (
            <TabsContent value="skills" forceMount>
              <Skills active={tab === "skills"} confirm={confirm} />
            </TabsContent>
          )}
          {hasLeader && (
            <TabsContent value="leader">
              <LeaderJoints telemetry={telemetry} />
            </TabsContent>
          )}
          {hasSignals && visited.has("signals") && (
            <TabsContent value="signals" forceMount>
              <Signals telemetry={telemetry} active={tab === "signals"} />
            </TabsContent>
          )}
          {hasInference && visited.has("inference") && (
            <TabsContent value="inference" forceMount>
              <Inference
                active={tab === "inference"}
                telemetry={telemetry}
                confirm={confirm}
                registry={registry}
              />
            </TabsContent>
          )}
          {hasOperations && visited.has("operations") && (
            <TabsContent value="operations" forceMount>
              <Operations active={tab === "operations"} confirm={confirm} registry={registry} />
            </TabsContent>
          )}
        </Suspense>
      </main>
      {dialog}
    </Tabs>
  )
}
