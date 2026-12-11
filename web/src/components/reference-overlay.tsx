import { useEffect, useId, useState, type ReactNode } from "react"
import { FormMessage } from "@/components/feedback"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { errorMessage, json } from "@/lib/api"

export type CameraImage = { src: string; width: number; height: number; camera_id?: string }
type Dataset = { id: string; label?: string; episodes: number }
type Episode = { index: number; frames: number; task: string }
const endpoint = "/api/reference-frame"

function formatDatasetLabel(dataset: Dataset): string {
  if (dataset.label) return dataset.label
  return dataset.id
    .replace(/[-_]+/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase())
}

function useReference<T>(path: string | null) {
  const [response, setResponse] = useState<{ path: string; value?: T; error?: string }>()
  useEffect(() => {
    if (!path) return
    const controller = new AbortController()
    void json<T>(path, { signal: controller.signal, timeoutMs: 7000 }).then((value) => {
      if (!controller.signal.aborted) setResponse({ path, value })
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setResponse({ path, error: errorMessage(error) })
    })
    return () => controller.abort()
  }, [path])
  return path && response?.path === path ? response : undefined
}

export function ReferenceOverlay({ active, children }: {
  active: boolean
  children: (image: CameraImage | undefined, opacity: number) => ReactNode
}) {
  const [dataset, setDataset] = useState("")
  const [episodeIndex, setEpisodeIndex] = useState<number>()
  const [frame, setFrame] = useState(0)
  const [opacity, setOpacity] = useState(50)
  const datasetId = useId()
  const episodeId = useId()
  const frameId = useId()
  const opacityId = useId()
  const list = useReference<{ datasets: Dataset[] }>(active ? endpoint : null)
  const datasetPath = dataset ? `${endpoint}?dataset=${encodeURIComponent(dataset)}` : null
  const episodes = useReference<{ episodes: Episode[] }>(active ? datasetPath : null)
  const entries = episodes?.value?.episodes ?? []
  const selected = entries.find(({ index }) => index === episodeIndex) ?? entries[0]
  const requested = active && datasetPath && selected
    ? `${datasetPath}&episode=${selected.index}&frame=${frame}` : null
  const reference = useReference<CameraImage>(requested)
  const error = list?.error || episodes?.error || reference?.error
  const pending = !!requested && !reference

  return (
    <>
      {active && <div className="reference-controls">
        <div className="field">
          <Label htmlFor={datasetId}>Dataset</Label>
          <NativeSelect id={datasetId} value={dataset} disabled={!list?.value}
            onChange={(event) => {
              setDataset(event.currentTarget.value)
              setEpisodeIndex(undefined)
              setFrame(0)
            }}>
            <NativeSelectOption value="">Select a dataset</NativeSelectOption>
            {list?.value?.datasets.map((item) => (
              <NativeSelectOption key={item.id} value={item.id}>
                {formatDatasetLabel(item)} · {item.episodes}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </div>
        <div className="field">
          <Label htmlFor={episodeId}>Episode</Label>
          <NativeSelect id={episodeId} value={selected?.index ?? ""} disabled={!selected}
            onChange={(event) => {
              setEpisodeIndex(Number(event.currentTarget.value))
              setFrame(0)
            }}>
            {!selected && <NativeSelectOption value="">Select an episode</NativeSelectOption>}
            {entries.map(({ index, task }) => (
              <NativeSelectOption key={index} value={index}>{index} · {task}</NativeSelectOption>
            ))}
          </NativeSelect>
        </div>
        <div className="field">
          <Label htmlFor={frameId}>Frame</Label>
          <Input id={frameId} type="number" min={0} max={selected ? selected.frames - 1 : 0} step={1}
            value={frame} disabled={!selected}
            onChange={(event) => {
              const next = event.currentTarget.valueAsNumber
              if (selected && Number.isInteger(next) && next >= 0 && next < selected.frames) setFrame(next)
            }} />
        </div>
        <div className="field reference-opacity">
          <Label htmlFor={opacityId}>Opacity <span className="muted">{opacity}%</span></Label>
          <input id={opacityId} type="range" min="0" max="100" step="1" value={opacity}
            disabled={!reference?.value} onChange={(event) => setOpacity(Number(event.currentTarget.value))} />
        </div>
        {error && <FormMessage message={{ text: error, error: true }} />}
        {!error && (pending || (dataset && !episodes)) && <span className="muted" role="status">Loading reference…</span>}
        {!error && list?.value?.datasets.length === 0 && <span className="muted">No datasets match this camera crop.</span>}
      </div>}
      {children(reference?.value, opacity / 100)}
    </>
  )
}
