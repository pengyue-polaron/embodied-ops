import { useEffect, useRef, useState } from "react"

const READ_TIMEOUT_MS = 3000
const WRITE_TIMEOUT_MS = 15000

export async function json<T>(path: string, options?: { values?: object; signal?: AbortSignal; timeoutMs?: number }): Promise<T> {
  const values = options?.values
  const timeout = AbortSignal.timeout(options?.timeoutMs ?? (values ? WRITE_TIMEOUT_MS : READ_TIMEOUT_MS))
  const response = await fetch(path, {
    cache: "no-store",
    signal: options?.signal ? AbortSignal.any([options.signal, timeout]) : timeout,
    ...(values && {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(values),
    }),
  })
  if (response.status === 401) {
    window.location.assign("/login")
    throw new Error("Sign in to continue.")
  }
  if (!response.ok) {
    const data = await response.json().catch(() => null)
    const { reason, detail, error } = data ?? {}
    const message = [reason || error, detail]
      .filter(Boolean)
      .map((part) => typeof part === "string" ? part : JSON.stringify(part))
      .join(" · ")
    throw Object.assign(new Error(message || `Request failed (${response.status}).`), { reason, detail })
  }
  return response.json() as Promise<T>
}

export function errorMessage(error: unknown) {
  if (error instanceof DOMException && error.name === "TimeoutError") return "The request timed out."
  return error instanceof Error ? error.message : "Request failed."
}

export function usePoll<T>(path: string, delay: number, enabled = true) {
  const [value, setValue] = useState<T | null>(null)
  const [error, setError] = useState("")
  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    let timer: number
    async function poll() {
      try {
        const next = await json<T>(path, { signal: controller.signal })
        if (controller.signal.aborted) return
        setValue(next)
        setError("")
      } catch (error) {
        if (controller.signal.aborted) return
        setValue(null)
        setError(errorMessage(error))
      }
      timer = window.setTimeout(poll, delay)
    }
    void poll()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
      setValue(null)
    }
  }, [path, delay, enabled])
  return { value, error }
}

export function useCommand() {
  const running = useRef(false)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState<{ text: string; error?: boolean }>()
  async function run(command: () => Promise<void>) {
    if (running.current) return
    running.current = true
    setPending(true)
    setMessage(undefined)
    try {
      await command()
    } catch (error) {
      setMessage({ text: errorMessage(error), error: true })
    } finally {
      running.current = false
      setPending(false)
    }
  }
  return { pending, message, setMessage, run }
}
