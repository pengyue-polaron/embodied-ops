import type { SignalSample } from "@/lib/contracts"

export const signalColor = (index: number) => `--signal-${index % 6 + 1}`

export type Series = {
  color: string
  dash: number[]
  values: (number | undefined)[]
}

export function paint(canvas: HTMLCanvasElement, samples: SignalSample[], series: Series[]) {
  const { width, height } = canvas.getBoundingClientRect()
  if (width < 100 || height < 70) return
  const ratio = window.devicePixelRatio || 1
  canvas.width = Math.round(width * ratio)
  canvas.height = Math.round(height * ratio)
  const context = canvas.getContext("2d")
  const values = series.flatMap((trace) => trace.values.filter((value): value is number => Number.isFinite(value)))
  if (!context || !samples.length || !values.length) return
  const style = getComputedStyle(canvas)
  context.scale(ratio, ratio)
  const low = Math.min(...values)
  const high = Math.max(...values)
  const margin = Math.max((high - low) * 0.1, 0.01)
  const min = low - margin
  const max = high + margin
  const start = samples[0][1]
  const duration = Math.max(samples[samples.length - 1][1] - start, 1)
  const left = 45, right = width - 12, top = 9, bottom = height - 24
  const x = (time: number) => left + (time - start) / duration * (right - left)
  const y = (value: number) => bottom - (value - min) / (max - min) * (bottom - top)
  context.font = "11px ui-monospace, monospace"
  context.fillStyle = style.getPropertyValue("--muted-foreground")
  context.strokeStyle = style.getPropertyValue("--border")
  for (let tick = 0; tick <= 4; tick++) {
    const fraction = tick / 4
    const value = min + (max - min) * fraction
    const time = start + duration * fraction
    context.beginPath()
    context.moveTo(left, y(value))
    context.lineTo(right, y(value))
    context.moveTo(x(time), top)
    context.lineTo(x(time), bottom)
    context.stroke()
    context.fillText(value.toFixed(2), 1, y(value) + 3)
    const label = time.toFixed(1) + "s"
    context.fillText(label, Math.min(x(time), right - context.measureText(label).width), bottom + 17)
  }
  for (const trace of series) {
    context.strokeStyle = style.getPropertyValue(trace.color)
    context.setLineDash(trace.dash)
    context.lineWidth = 1.7
    context.beginPath()
    let connected = false
    trace.values.forEach((value, index) => {
      if (value === undefined || !Number.isFinite(value)) {
        connected = false
        return
      }
      const method = connected ? "lineTo" : "moveTo"
      context[method](x(samples[index][1]), y(value))
      connected = true
    })
    context.stroke()
  }
}
