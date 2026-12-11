import { lazy, Suspense, useEffect, useState } from "react"
import { createRoot } from "react-dom/client"
import { Login } from "@/components/account"
import { WorkspaceLoading } from "@/components/feedback"
import type { WorkspaceCapabilities } from "@/lib/contracts"
import { initTheme } from "@/lib/theme"
import "./theme.css"

initTheme()

const Workspace = lazy(() => import("./app"))

const fallbackCapabilities: WorkspaceCapabilities = {
  robot_id: "robot",
  title: "Embodied Workspace",
  auth_enabled: false,
  control_enabled: true,
  features: ["operations", "signals"],
  cameras: [],
  viewer_3d: "none",
  default_tab: "overview",
}

function Boot() {
  const isLogin = window.location.pathname === "/login"
  const [capabilities, setCapabilities] = useState<WorkspaceCapabilities | null>(null)

  useEffect(() => {
    let cancelled = false
    fetch("/api/capabilities", { cache: "no-store" })
      .then((res) => (res.ok ? res.json() : fallbackCapabilities))
      .then((data: WorkspaceCapabilities) => {
        if (cancelled) return
        setCapabilities(data)
        document.title = isLogin ? `Sign in · ${data.title}` : `${data.title} · Workspace`
      })
      .catch(() => {
        if (!cancelled) setCapabilities(fallbackCapabilities)
      })
    return () => {
      cancelled = true
    }
  }, [isLogin])

  if (!capabilities) return <WorkspaceLoading />
  if (isLogin) return <Login title={capabilities.title} subtitle={capabilities.subtitle} />
  return (
    <Suspense fallback={<WorkspaceLoading />}>
      <Workspace capabilities={capabilities} />
    </Suspense>
  )
}

createRoot(document.getElementById("root")!).render(<Boot />)
