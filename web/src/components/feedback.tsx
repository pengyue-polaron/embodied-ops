import { useLayoutEffect, useRef, useState, type ComponentProps } from "react"
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog"

export type Tone = "neutral" | "ok" | "warning" | "error"

export function Status({ tone = "neutral", ...props }: ComponentProps<"span"> & { tone?: Tone }) {
  return <span className="status" data-tone={tone} {...props} />
}

export function FormMessage({ message }: { message?: { text: string; error?: boolean } }) {
  return message && <p className="form-message" data-error={message.error} role="status">{message.text}</p>
}

type Confirmation = { title: string; description: string; action?: string }
export type Confirm = (prompt: Confirmation) => Promise<boolean>

export function useConfirm() {
  const [prompt, setPrompt] = useState<Confirmation>()
  const response = useRef<((choice: boolean) => void) | null>(null)
  const focusOrigin = useRef<HTMLElement | null>(null)
  const confirm: Confirm = (next) => {
    if (response.current) return Promise.resolve(false)
    focusOrigin.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    setPrompt(next)
    return new Promise((resolve) => { response.current = resolve })
  }
  function finish(choice: boolean) {
    response.current?.(choice)
    response.current = null
    setPrompt(undefined)
  }

  const dialog = (
    <AlertDialog open={!!prompt} onOpenChange={(open) => { if (!open) finish(false) }}>
      <AlertDialogContent onCloseAutoFocus={(event) => { event.preventDefault(); focusOrigin.current?.focus() }}>
        <AlertDialogHeader>
          <AlertDialogTitle>{prompt?.title}</AlertDialogTitle>
          <AlertDialogDescription>{prompt?.description}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={() => finish(true)}>{prompt?.action || "Confirm"}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
  return { confirm, dialog }
}

export function WorkflowLog({ log }: { log: string }) {
  const ref = useRef<HTMLPreElement>(null)
  const follow = useRef(true)
  useLayoutEffect(() => {
    if (follow.current && ref.current) ref.current.scrollTop = ref.current.scrollHeight
  }, [log])
  return <pre className="log-view" aria-label="Operation log" ref={ref} onScroll={({ currentTarget: element }) => {
    follow.current = element.scrollHeight - element.scrollTop <= element.clientHeight + 16
  }}>{log}</pre>
}


export function WorkspaceLoading({ pane = false }: { pane?: boolean }) {
  return <div className="workspace-loading" data-pane={pane || undefined}
    role="status" aria-label={pane ? "Loading panel" : "Loading workspace"}>
    <span aria-hidden="true" />
  </div>
}
