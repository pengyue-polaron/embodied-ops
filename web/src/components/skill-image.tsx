import { useState, type PointerEvent } from "react"

type Point = [number, number]
export type Bbox = [number, number, number, number]

function pixel(event: PointerEvent<HTMLImageElement>): Point {
  const image = event.currentTarget
  const rect = image.getBoundingClientRect()
  const clamp = (fraction: number, size: number) => Math.round(Math.max(0, Math.min(1, fraction)) * size)
  return [
    clamp((event.clientX - rect.left) / rect.width, image.naturalWidth),
    clamp((event.clientY - rect.top) / rect.height, image.naturalHeight),
  ]
}

function bounds([x, y]: Point, [u, v]: Point): Bbox {
  return [Math.min(x, u), Math.min(y, v), Math.max(x, u), Math.max(y, v)]
}

export function SkillImage({ jpeg, bbox, onSelect }: {
  jpeg: string
  bbox?: Bbox
  onSelect?: (box: Bbox) => void
}) {
  const [[width, height], setSize] = useState<Point>([0, 0])
  const [drag, setDrag] = useState<{ start: Point; end: Point }>()
  const box = drag ? bounds(drag.start, drag.end) : bbox

  return (
    <div className="skill-image">
      <img
        src={`data:image/jpeg;base64,${jpeg}`}
        alt="Skill observation"
        draggable={false}
        className={onSelect ? "cursor-crosshair touch-none select-none" : undefined}
        onLoad={({ currentTarget }) => setSize([currentTarget.naturalWidth, currentTarget.naturalHeight])}
        onPointerDown={(event) => {
          if (!onSelect || !event.isPrimary || event.button !== 0) return
          event.currentTarget.setPointerCapture(event.pointerId)
          const start = pixel(event)
          setDrag({ start, end: start })
        }}
        onPointerMove={(event) => {
          if (drag && event.isPrimary) setDrag({ ...drag, end: pixel(event) })
        }}
        onPointerUp={(event) => {
          if (!drag || !event.isPrimary) return
          const next = bounds(drag.start, pixel(event))
          setDrag(undefined)
          if (next[0] < next[2] && next[1] < next[3]) onSelect?.(next)
        }}
        onLostPointerCapture={() => setDrag(undefined)}
      />
      {box && width > 0 && (
        <span style={{
          left: `${100 * box[0] / width}%`,
          top: `${100 * box[1] / height}%`,
          width: `${100 * (box[2] - box[0]) / width}%`,
          height: `${100 * (box[3] - box[1]) / height}%`,
        }} />
      )}
    </div>
  )
}
