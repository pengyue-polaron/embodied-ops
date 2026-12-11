import { useEffect, useState } from "react"
import { errorMessage, json } from "@/lib/api"
import type { Catalog, FormValues, WorkflowField } from "@/lib/contracts"

export function useCatalog(enabled: boolean) {
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [error, setError] = useState("")
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    setCatalog(null)
    setError("")
    json<Catalog>("/api/catalog", { signal: controller.signal })
      .then((next) => { if (!controller.signal.aborted) setCatalog(next) })
      .catch((error: unknown) => { if (!controller.signal.aborted) setError(errorMessage(error)) })
    return () => controller.abort()
  }, [enabled, attempt])
  return { catalog, error, retry: () => setAttempt((value) => value + 1) }
}

export function fieldOptions(field: WorkflowField, values: FormValues) {
  return (field.options || []).filter((option) => !field.depends_on || option.depends_value === values[field.depends_on])
}
