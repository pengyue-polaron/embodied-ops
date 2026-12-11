import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react"
import { Checkbox } from "@/components/ui/checkbox"
import { Label } from "@/components/ui/label"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { json } from "@/lib/api"
import type { BimanualSignalSample, SignalSample, SignalWindow, Telemetry } from "@/lib/contracts"
import { paint, signalColor, type Series } from "@/lib/plot"

const emptyWindow: SignalWindow = { joints: [], latest: 0, oldest: 0, samples: [] }

function sampleSeq(sample: SignalSample | BimanualSignalSample): number {
  return Array.isArray(sample) ? sample[0] : sample.seq
}

function isBimanualWindow(samples: (SignalSample | BimanualSignalSample)[]): boolean {
  return samples.length > 0 && !Array.isArray(samples[0])
}

function toTupleSamples(
  samples: (SignalSample | BimanualSignalSample)[],
  side: "left" | "right",
): SignalSample[] {
  if (samples.length === 0) return []
  if (Array.isArray(samples[0])) return samples as SignalSample[]
  return (samples as BimanualSignalSample[]).map((row) => {
    const leader = side === "left" ? row.left_leader : row.right_leader
    const follower = side === "left" ? row.left_follower : row.right_follower
    const gripper = side === "left" ? row.left_gripper : row.right_gripper
    return [
      row.seq,
      row.t,
      [follower, leader, null],
      [gripper ? [gripper[1]] : null, gripper ? [gripper[0]] : null, null],
    ]
  })
}

function useSignals(enabled: boolean) {
  const [data, setData] = useState<SignalWindow>(emptyWindow)
  const recent = useRef(emptyWindow)
  useEffect(() => {
    if (!enabled) {
      recent.current = emptyWindow
      setData(emptyWindow)
      return
    }
    const controller = new AbortController()
    let timer: number
    async function poll() {
      try {
        const previous = recent.current
        const update = await json<SignalWindow>(`/api/signals?after=${previous.latest}`, {
          signal: controller.signal,
        })
        if (controller.signal.aborted) return
        const retained =
          update.latest < previous.latest || update.joints.join() !== previous.joints.join()
            ? []
            : previous.samples.filter((row) => sampleSeq(row) >= update.oldest)
        const next = { ...update, samples: [...retained, ...update.samples] }
        recent.current = next
        setData(next)
      } catch {
        if (controller.signal.aborted) return
        recent.current = emptyWindow
        setData(emptyWindow)
      }
      timer = window.setTimeout(poll, 500)
    }
    void poll()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [enabled])
  return data
}

const a1JointLabels = ["Measured", "Staged", "Forwarded"]
const a1GripperLabels = ["Measured", "Target", "Forwarded"]
const bimanualJointLabels = ["Follower", "Leader"]
const bimanualGripperLabels = ["Follower", "Leader"]
const jointDashes = [[], [6, 4], [2, 4]]
const gripperColors = [0, 2, 1]

export default function Signals({ telemetry, active }: { telemetry: Telemetry | null; active: boolean }) {
  const { joints, samples: rawSamples } = useSignals(active && telemetry !== null)
  const bimanual = isBimanualWindow(rawSamples) || Object.keys(telemetry?.twin?.arms ?? {}).length > 1
  const [side, setSide] = useState<"left" | "right">("right")
  const [joint, setJoint] = useState("all")
  const [jointSelection, setJointSelection] = useState([0])
  const [gripperSelection, setGripperSelection] = useState([0, 1])

  const samples = useMemo(() => toTupleSamples(rawSamples, side), [rawSamples, side])
  const jointLabels = bimanual ? bimanualJointLabels : a1JointLabels
  const gripperLabels = bimanual ? bimanualGripperLabels : a1GripperLabels
  const unitJoint = bimanual ? "deg" : "rad"
  const unitGripper = bimanual ? "deg" : "mm"

  const selectedJoint = joints.includes(joint) ? joint : "all"
  const indices =
    selectedJoint === "all" ? joints.map((_, index) => index) : [joints.indexOf(selectedJoint)]
  const activeJointSel = jointSelection.filter((s) => s < jointLabels.length)
  const activeGripperSel = gripperSelection.filter((s) => s < gripperLabels.length)

  const jointSeries = activeJointSel.flatMap((source) =>
    indices.map((index) => ({
      color: signalColor(index),
      dash: jointDashes[source],
      values: samples.map((row) => row[2][source]?.[index]),
    })),
  )
  const gripperSeries = activeGripperSel.map((source) => ({
    color: signalColor(gripperColors[source]),
    dash: [],
    values: samples.map((row) => row[3][source]?.[0]),
  }))

  return (
    <div className="signals-grid">
      <div className="workspace-column">
        <section className="workspace-section" aria-label="Joint position">
          <header className="section-heading">
            <h2>
              Joint position <span className="unit">{unitJoint}</span>
            </h2>
            <div className="row">
              {bimanual && (
                <NativeSelect
                  size="sm"
                  aria-label="Arm side"
                  value={side}
                  onChange={(event) => setSide(event.currentTarget.value === "left" ? "left" : "right")}
                >
                  <NativeSelectOption value="left">Left arm</NativeSelectOption>
                  <NativeSelectOption value="right">Right arm</NativeSelectOption>
                </NativeSelect>
              )}
              <NativeSelect
                size="sm"
                aria-label="Joint"
                value={selectedJoint}
                onChange={(event) => setJoint(event.currentTarget.value)}
              >
                <NativeSelectOption value="all">All joints</NativeSelectOption>
                {joints.map((name) => (
                  <NativeSelectOption key={name} value={name}>
                    {name}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </div>
          </header>
          <div className="section-body">
            <SeriesControls
              labels={jointLabels}
              selection={activeJointSel}
              onChange={setJointSelection}
            />
            <div className="joint-legend" aria-label="Joint colors">
              {joints.map((name, index) => (
                <StatusTrace key={name} color={signalColor(index)} name={name} />
              ))}
            </div>
            <Plot
              label="Joint position over time"
              empty="Waiting for joint feedback"
              samples={samples}
              series={jointSeries}
            />
          </div>
        </section>
        <section className="workspace-section" aria-label="Gripper stroke">
          <header className="section-heading">
            <h2>
              Gripper <span className="unit">{unitGripper}</span>
            </h2>
          </header>
          <div className="section-body">
            <SeriesControls
              labels={gripperLabels}
              selection={activeGripperSel}
              onChange={setGripperSelection}
            />
            <Plot
              label="Gripper over time"
              empty="Waiting for gripper feedback"
              samples={samples}
              series={gripperSeries}
            />
          </div>
        </section>
        {telemetry?.leader_positions !== undefined && (
          <section className="workspace-section" aria-label="Leader positions">
            <header className="section-heading">
              <h2>SO Leader</h2>
            </header>
            <div className="section-body">
              {telemetry.leader_positions ? (
                <dl className="position-list">
                  {Object.entries(telemetry.leader_positions).map(([name, value]) => (
                    <div key={name}>
                      <dt>
                        {name
                          .replace(/\.pos$/, "")
                          .replace(/^joint(\d+)$/, (_, index) => `Joint ${Number(index) + 1}`)}
                      </dt>
                      <dd>
                        {value.toFixed(1)}
                        {name === "gripper.pos" ? "%" : "°"}
                      </dd>
                    </div>
                  ))}
                </dl>
              ) : (
                <p className="muted">Waiting for leader feedback</p>
              )}
            </div>
          </section>
        )}
      </div>
      <Logs telemetry={telemetry} />
    </div>
  )
}

function StatusTrace({ color, name }: { color: string; name: string }) {
  return <span style={{ "--trace": `var(${color})` } as CSSProperties}>{name}</span>
}

function SeriesControls({
  labels,
  selection,
  onChange,
}: {
  labels: string[]
  selection: number[]
  onChange: (value: number[]) => void
}) {
  return (
    <div className="plot-tools">
      {labels.map((label, index) => (
        <Label key={label} className="check-field">
          <Checkbox
            checked={selection.includes(index)}
            onCheckedChange={(enabled) =>
              onChange(
                enabled
                  ? [...selection, index].sort()
                  : selection.filter((item) => item !== index),
              )
            }
          />
          {label}
        </Label>
      ))}
    </div>
  )
}

function Plot({
  label,
  empty,
  samples,
  series,
}: {
  label: string
  empty: string
  samples: SignalSample[]
  series: Series[]
}) {
  const ref = useRef<HTMLCanvasElement>(null)
  const available = series.some(({ values }) => values.some(Number.isFinite))
  useEffect(() => {
    const canvas = ref.current
    if (!canvas) return
    const observer = new ResizeObserver(() => paint(canvas, samples, series))
    const theme = window.matchMedia("(prefers-color-scheme: dark)")
    const redraw = () => paint(canvas, samples, series)
    observer.observe(canvas)
    theme.addEventListener("change", redraw)
    redraw()
    return () => {
      observer.disconnect()
      theme.removeEventListener("change", redraw)
    }
  }, [samples, series])
  return (
    <div className="chart">
      <canvas ref={ref} role="img" aria-label={label} />
      {!available && <p>{empty}</p>}
    </div>
  )
}

function Logs({ telemetry }: { telemetry: Telemetry | null }) {
  const [source, setSource] = useState<"diagnostics" | "workflow">("diagnostics")
  const [threshold, setThreshold] = useState(10)
  const hasRosLogs = Array.isArray(telemetry?.logs)
  const logs = hasRosLogs
    ? (telemetry!.logs ?? []).filter(({ level }) => level >= threshold).reverse()
    : []
  return (
    <div className="workspace-column">
      <section className="workspace-section" aria-label="Raw telemetry">
        <header className="section-heading">
          <h2>Raw telemetry</h2>
          <NativeSelect
            size="sm"
            aria-label="Source"
            value={source}
            onChange={(event) =>
              setSource(event.currentTarget.value === "workflow" ? "workflow" : "diagnostics")
            }
          >
            <NativeSelectOption value="diagnostics">Diagnostics</NativeSelectOption>
            <NativeSelectOption value="workflow">Operation status</NativeSelectOption>
          </NativeSelect>
        </header>
        <pre className="log-view">
          {telemetry && JSON.stringify(telemetry[source] ?? {}, null, 2)}
        </pre>
      </section>
      {hasRosLogs && (
        <section className="workspace-section" aria-label="ROS logs">
          <header className="section-heading">
            <h2>Runtime logs</h2>
            <NativeSelect
              size="sm"
              aria-label="Log level"
              value={threshold}
              onChange={(event) => setThreshold(Number(event.currentTarget.value))}
            >
              <NativeSelectOption value={10}>All levels</NativeSelectOption>
              <NativeSelectOption value={20}>Info and above</NativeSelectOption>
              <NativeSelectOption value={30}>Warning and above</NativeSelectOption>
              <NativeSelectOption value={40}>Error and above</NativeSelectOption>
            </NativeSelect>
          </header>
          <div className="log-list">
            {logs.length ? (
              logs.map((item, index) => (
                <div className="log-line" key={`${item.seconds}:${index}`}>
                  <strong>
                    {new Date(item.seconds * 1000).toLocaleTimeString("en-GB")} {item.name}
                  </strong>
                  <p>{item.message}</p>
                </div>
              ))
            ) : (
              <p className="inline-empty">No logs at this level</p>
            )}
          </div>
        </section>
      )}
    </div>
  )
}
