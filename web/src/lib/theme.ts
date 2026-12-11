import { useEffect, useState } from "react"

export type ResolvedTheme = "light" | "dark"

const STORAGE_KEY = "embodied-ops-theme"
const THEME_EVENT = "embodied-ops-theme-change"

let activeTheme: ResolvedTheme | null = null
let hasManualOverride = false

function systemTheme(): ResolvedTheme {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"
}

export function getResolvedTheme(): ResolvedTheme {
  if (activeTheme) return activeTheme
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY)
    if (stored === "light" || stored === "dark") {
      activeTheme = stored
      hasManualOverride = true
      return stored
    }
  } catch {
    // Ignore storage failures in restricted contexts.
  }
  activeTheme = systemTheme()
  return activeTheme
}

export function applyTheme(theme: ResolvedTheme, persist = false) {
  activeTheme = theme
  if (persist) {
    hasManualOverride = true
    try {
      window.localStorage.setItem(STORAGE_KEY, theme)
    } catch {
      // Ignore storage failures.
    }
  }
  document.documentElement.dataset.theme = theme
  window.dispatchEvent(new CustomEvent<ResolvedTheme>(THEME_EVENT, { detail: theme }))
}

export function initTheme() {
  document.documentElement.dataset.theme = getResolvedTheme()
}

export function useTheme(): { theme: ResolvedTheme; toggleTheme: () => void } {
  const [theme, setTheme] = useState<ResolvedTheme>(() => getResolvedTheme())

  useEffect(() => {
    document.documentElement.dataset.theme = theme
  }, [theme])

  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)")
    const onMedia = () => {
      if (hasManualOverride) return
      const next: ResolvedTheme = mq.matches ? "dark" : "light"
      setTheme(next)
      applyTheme(next, false)
    }
    const onCustom = (event: Event) => {
      const detail = (event as CustomEvent<ResolvedTheme>).detail
      if (detail === "light" || detail === "dark") setTheme(detail)
    }
    mq.addEventListener("change", onMedia)
    window.addEventListener(THEME_EVENT, onCustom)
    return () => {
      mq.removeEventListener("change", onMedia)
      window.removeEventListener(THEME_EVENT, onCustom)
    }
  }, [])

  function toggleTheme() {
    const next: ResolvedTheme = theme === "dark" ? "light" : "dark"
    setTheme(next)
    applyTheme(next, true)
  }

  return { theme, toggleTheme }
}
