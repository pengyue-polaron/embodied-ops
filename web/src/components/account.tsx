import { useState, type FormEvent } from "react"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { FormMessage } from "@/components/feedback"
import { json, useCommand } from "@/lib/api"

export function Login({ title = "Robot Workspace", subtitle }: { title?: string; subtitle?: string }) {
  const incorrect = new URLSearchParams(window.location.search).get("invalid") === "1"
  return (
    <main className="login-page">
      <section className="login-form">
        <div className="login-heading">
          <h1>{title}</h1>
          {subtitle && <p className="muted">{subtitle}</p>}
        </div>
        <form action="/login" method="post" className="field-form" autoComplete="off">
          <label className="field">Password<Input name="password" type="password" autoComplete="off" required /></label>
          {incorrect && <p className="form-message" data-error="true" role="alert">Incorrect password.</p>}
          <Label className="check-field cursor-pointer">
            <Checkbox name="remember" value="1" />
            Remember this browser
          </Label>
          <Button type="submit">Sign in</Button>
        </form>
      </section>
    </main>
  )
}

export function PasswordSettings() {
  const command = useCommand()
  const [open, setOpen] = useState(false)
  function changeOpen(next: boolean) {
    if (command.pending && !next) return
    command.setMessage(undefined)
    setOpen(next)
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const values = Object.fromEntries(new FormData(form))
    void command.run(async () => {
      await json("/api/password", { values })
      form.reset()
      command.setMessage({ text: "Password updated." })
    })
  }
  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogTrigger asChild><Button variant="ghost" size="sm">Password</Button></DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Change password</DialogTitle>
          <DialogDescription>Changing your password signs out other sessions.</DialogDescription>
        </DialogHeader>
        <form className="field-form" autoComplete="off" onSubmit={submit}>
          <label className="field">Current password<Input name="current" type="password" autoComplete="off" required /></label>
          <label className="field">New password<Input name="new" type="password" autoComplete="off" required /></label>
          <FormMessage message={command.message} />
          <DialogFooter>
            <Button type="button" variant="ghost" disabled={command.pending} onClick={() => changeOpen(false)}>Close</Button>
            <Button type="submit" disabled={command.pending}>Save password</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
