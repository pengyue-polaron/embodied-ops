import { useEffect, useState } from "react"
import { FormMessage, Status } from "@/components/feedback"
import { Button } from "@/components/ui/button"
import { json, useCommand, usePoll } from "@/lib/api"
import { normalizeWorkflow, type Telemetry, type WorkflowStatus } from "@/lib/contracts"

const workflowId = "leader-inspect"
const resetWorkflowId = "leader-reset"
const motors = ["joint0", "joint1", "joint2", "joint3", "joint4", "joint5", "gripper"]
const minimumHighlight = 1
type Baseline = { runId: string; positions: Record<string, number> }

function angularDelta(value: number, baseline: number) {
  return value - baseline - 360 * Math.round((value - baseline) / 360)
}

export default function LeaderJoints({ telemetry }: { telemetry: Telemetry | null }) {
  const { value: status } = usePoll<WorkflowStatus>("/api/status", 750)
  const command = useCommand()
  const interrupt = useCommand()
  const [baseline, setBaseline] = useState<Baseline | null>(null)
  const [resetPositions, setResetPositions] = useState<Record<string, number> | null>(null)
  const [resetMessage, setResetMessage] = useState("")
  const inspecting = status?.active && status.workflow === workflowId
  const resetting = !!status?.active && status.workflow === resetWorkflowId
  const armed = resetting && status.input_actions.some(({ id }) => id === "move")
  const runId = inspecting ? status.run_id : ""
  const wf = normalizeWorkflow(telemetry?.workflow)
  const positions = inspecting && wf?.available && wf.run_id === runId
    ? telemetry?.leader_positions : null
  const ready = !!positions && motors.every((motor) => Number.isFinite(positions[`${motor}.pos`]))
  const blocked = !status?.control_enabled || command.pending || !!status.active && !inspecting

  useEffect(() => {
    const abort = new AbortController()
    void json<{ positions: Record<string, number> | null }>("/api/leader/reset", { signal: abort.signal })
      .then(({ positions }) => {
        if (abort.signal.aborted) return
        setResetPositions(positions)
        if (!positions) setResetMessage("Leader reset is disabled.")
      })
      .catch(() => { if (!abort.signal.aborted) setResetMessage("Reset positions unavailable.") })
    return () => abort.abort()
  }, [])

  useEffect(() => {
    if (!ready || !positions || !runId) return
    setBaseline((previous) => previous?.runId === runId ? previous : { runId, positions })
  }, [ready, positions, runId])

  const reference = baseline?.runId === runId ? baseline.positions : undefined
  const rows = motors.map((motor, id) => {
    const key = `${motor}.pos`
    const angle = ready ? positions[key] : undefined
    const reset = resetPositions?.[key]
    const origin = reference?.[key]
    const delta = angle === undefined || origin === undefined
      ? undefined
      : id === 6 ? angle - origin : angularDelta(angle, origin)
    const resetGap = angle === undefined || reset === undefined
      ? undefined
      : Math.abs(id === 6 ? angle - reset : angularDelta(angle, reset))
    return { id, motor, angle, reset, resetGap, delta, unit: id === 6 ? "%" : "°" }
  })
  const mostMoved = rows.slice(0, -1).reduce((largest, row) =>
    Math.abs(row.delta ?? 0) > Math.abs(largest.delta ?? 0) ? row : largest)
  const highlighted = Math.abs(mostMoved.delta ?? 0) >= minimumHighlight ? mostMoved.id : -1
  const resetRun = status?.workflow === resetWorkflowId
  const failed = status?.state === "failed" && (status.workflow === workflowId || resetRun)
    || resetRun && status.state === "stopped" && status.exit_code !== 130 && status.exit_code !== 0
  const issue = failed ? status.logs.filter((line) => line.startsWith("[FAIL]")).at(-1)?.replace(/^\[FAIL\]\s*/, "")
    ?? "The SO Leader operation failed. See Operations for the log." : undefined

  function prepareReset() {
    if (!status?.control_enabled || !resetPositions || command.pending || status.active && !inspecting) return
    void command.run(async () => {
      if (inspecting) await json("/api/stop", { values: { run_id: status.run_id } })
      await json("/api/start", { values: { workflow: resetWorkflowId, values: {} } })
    })
  }

  const resetState = status?.state === "stopping" ? "Stopping reset"
    : armed ? "Ready to reset"
    : resetting ? "Resetting leader"
    : failed ? "Reset failed"
    : status?.state === "stopped" ? "Reset stopped"
    : status?.state === "succeeded" ? "Reset complete" : "Idle"

  return (
    <section className="leader-joints">
      <div className="leader-status">
        <Status role="status" tone={ready ? "ok" : failed ? "error" : "neutral"}>
          {resetRun ? resetState : ready ? "Reading · torque off" : inspecting ? "Waiting for readings" : failed ? "Read failed" : "Idle"}
        </Status>
      </div>
      <p>Support the arm and move one physical joint at a time. Set a fresh baseline before each check.</p>
      <div className="workflow-actions">
        {resetting ? (
          <>
            {armed && <Button disabled={!status.control_enabled || command.pending || interrupt.pending} onClick={() => void command.run(async () => {
              await json("/api/input", { values: { action: "move", run_id: status.run_id, input_revision: status.input_revision } })
            })}>Start reset</Button>}
            <Button variant="destructive" disabled={!status.control_enabled || interrupt.pending || status.state === "stopping"}
              onClick={() => void interrupt.run(async () => {
                await json("/api/stop", { values: { run_id: status.run_id } })
              })}>Stop reset</Button>
          </>
        ) : inspecting ? (
          <Button variant="secondary" disabled={blocked || status.state === "stopping"}
            onClick={() => void command.run(async () => {
              await json("/api/stop", { values: { run_id: runId } })
            })}>Stop readings</Button>
        ) : (
          <Button disabled={blocked} onClick={() => void command.run(async () => {
            await json("/api/start", { values: { workflow: workflowId, values: {} } })
          })}>Start readings</Button>
        )}
        {!resetting && <>
          <Button variant="ghost" disabled={!ready || !positions}
            onClick={() => { if (positions) setBaseline({ runId, positions }) }}>Set baseline</Button>
          <Button variant="secondary" disabled={blocked || !resetPositions || status?.state === "stopping"}
            onClick={prepareReset}>Prepare reset</Button>
        </>}
        {status?.active && !inspecting && !resetting && <span className="muted">Another operation is running.</span>}
      </div>
      {resetting && <p className="muted">Clear the work area before starting. If motion is unsafe, use the physical power cutoff.</p>}
      <FormMessage message={interrupt.message ?? command.message ?? (issue ? { text: issue, error: true } : undefined)} />
      {resetMessage && <p className="muted" role="status">{resetMessage}</p>}
      <table className="leader-table">
        <caption className="sr-only">Live encoder positions, configured reset targets and change since the baseline</caption>
        <thead><tr><th scope="col">Motor ID</th><th scope="col">Encoder</th><th scope="col">Live position</th><th scope="col">Reset position</th><th scope="col">Since baseline</th></tr></thead>
        <tbody>{rows.map(({ id, motor, angle, reset, resetGap, delta, unit }) => (
          <tr key={id} data-moved={id === highlighted ? "" : undefined}>
            <th scope="row">{id}</th><td>{motor}</td>
            <td>{angle === undefined ? "—" : `${angle.toFixed(2)}${unit}`}</td>
            <td>
              {reset === undefined ? "—" : `${reset.toFixed(2)}${unit}`}
              {resetGap !== undefined && <small className="leader-reset-gap">{resetGap.toFixed(2)}{unit} away</small>}
            </td>
            <td>{delta === undefined ? "—" : `${delta > 0 ? "+" : ""}${delta.toFixed(2)}${unit}`}</td>
          </tr>
        ))}</tbody>
      </table>
    </section>
  )
}
