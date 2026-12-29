import { useCallback, useEffect, useRef, useState, type FormEvent } from "react"
import { Archive, Check, Clock3, Edit, Play, Plus, RefreshCw, RotateCcw, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { createVideoMoment, getVideoMoments, setVideoMomentStatus, updateVideoMoment, type LibraryMoment } from "@/lib/library-moments"
import { SIDECAR_BASE } from "@/lib/api"

type Props = { videoId: string; duration: number | null }

const CATEGORIES = [
  "curvas", "estradas", "paisagens", "cidades", "pontos turísticos",
  "encontros", "abastecimentos", "situações engraçadas", "pilotagem",
  "nascer do sol", "pôr do sol", "fogo", "fumaça", "veículo parado",
  "ocorrência na estrada", "outro",
]

function timestamp(seconds: number): string {
  const safe = Math.max(0, seconds)
  const minutes = Math.floor(safe / 60)
  const whole = Math.floor(safe % 60)
  return `${String(minutes).padStart(2, "0")}:${String(whole).padStart(2, "0")}`
}

export function LibraryMomentsPanel({ videoId, duration }: Props) {
  const [moments, setMoments] = useState<LibraryMoment[]>([])
  const [selectedMoment, setSelectedMoment] = useState<LibraryMoment | null>(null)
  const [playerOpen, setPlayerOpen] = useState(false)
  const playerRef = useRef<HTMLVideoElement>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [error, setError] = useState("")
  const [category, setCategory] = useState("paisagens")
  const [title, setTitle] = useState("")
  const [description, setDescription] = useState("")
  const [start, setStart] = useState("0")
  const [end, setEnd] = useState("5")

  const refresh = useCallback(async () => {
    setLoading(true)
    setError("")
    try {
      setMoments(await getVideoMoments(videoId, true))
    } catch (err) {
      setError(err instanceof Error ? err.message : "Não foi possível carregar os momentos.")
    } finally {
      setLoading(false)
    }
  }, [videoId])

  useEffect(() => { void refresh() }, [refresh])

  useEffect(() => {
    const player = playerRef.current
    if (!player || !playerOpen || !selectedMoment || player.readyState < 1) return
    player.currentTime = selectedMoment.start_seconds
    void player.play().catch(() => {
      setError("A reprodução automática foi bloqueada pelo navegador. Use o botão Play do player.")
    })
  }, [playerOpen, selectedMoment])

  const startValue = Number(start)
  const endValue = Number(end)
  const validInterval =
    Number.isFinite(startValue) && Number.isFinite(endValue) &&
    startValue >= 0 && endValue >= startValue &&
    (duration == null || endValue <= duration)

  const resetForm = () => {
    setEditingId(null)
    setCategory("paisagens")
    setTitle("")
    setDescription("")
    setStart("0")
    setEnd("5")
  }

  const beginEdit = (moment: LibraryMoment) => {
    setEditingId(moment.id)
    setCategory(moment.category)
    setTitle(moment.title ?? "")
    setDescription(moment.description ?? "")
    setStart(String(moment.start_seconds))
    setEnd(String(moment.end_seconds))
    setError("")
  }

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!validInterval || !category.trim()) return
    setSaving(true)
    setError("")
    try {
      const payload = {
        category: category.trim(),
        title: title.trim() || undefined,
        description: description.trim() || undefined,
        start_seconds: startValue,
        end_seconds: endValue,
      }
      if (editingId) {
        const updated = await updateVideoMoment(editingId, payload)
        setMoments((current) => current.map((item) => item.id === updated.id ? updated : item)
          .sort((a, b) => a.start_seconds - b.start_seconds || a.end_seconds - b.end_seconds))
      } else {
        const created = await createVideoMoment(videoId, payload)
        setMoments((current) => [...current, created].sort(
          (a, b) => a.start_seconds - b.start_seconds || a.end_seconds - b.end_seconds,
        ))
      }
      resetForm()
    } catch (err) {
      setError(err instanceof Error ? err.message : "Não foi possível salvar o momento.")
    } finally {
      setSaving(false)
    }
  }

  const changeStatus = async (moment: LibraryMoment) => {
    const action = moment.status === "active" ? "archive" : "restore"
    setError("")
    try {
      const updated = await setVideoMomentStatus(moment.id, action)
      setMoments((current) => current.map((item) => item.id === updated.id ? updated : item))
      if (editingId === moment.id) resetForm()
      if (selectedMoment?.id === moment.id && action === "archive") {
        setSelectedMoment(null)
        setPlayerOpen(false)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Não foi possível alterar o status do momento.")
    }
  }

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0">
        <div>
          <CardTitle className="text-base">Momentos deste vídeo</CardTitle>
          <p className="mt-1 text-xs text-muted-foreground">
            Seleções editoriais independentes da análise técnica. O vídeo original não será alterado.
          </p>
        </div>
        <Button type="button" variant="outline" size="sm" onClick={() => void refresh()} disabled={loading}>
          <RefreshCw className={`mr-2 size-4 ${loading ? "animate-spin" : ""}`} /> Atualizar
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        {playerOpen && (
          <section className="space-y-2 rounded-md border p-3" aria-label="Reprodução do vídeo">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-sm font-medium">
                {selectedMoment ? `Assistindo: ${selectedMoment.title || selectedMoment.category}` : "Vídeo completo"}
              </p>
              {selectedMoment && (
                <Button type="button" size="sm" variant="outline" onClick={() => setSelectedMoment(null)}>
                  Vídeo completo
                </Button>
              )}
            </div>
            <video
              key={selectedMoment?.id ?? "full-video"}
              ref={playerRef}
              className="w-full rounded-md bg-black"
              controls
              playsInline
              preload="metadata"
              src={`${SIDECAR_BASE}/library/videos/${encodeURIComponent(videoId)}/stream`}
              onLoadedMetadata={(event) => {
                if (selectedMoment) {
                  event.currentTarget.currentTime = selectedMoment.start_seconds
                  void event.currentTarget.play().catch(() => {
                    setError("A reprodução automática foi bloqueada pelo navegador. Use o botão Play do player.")
                  })
                }
              }}
              onTimeUpdate={(event) => {
                if (selectedMoment && event.currentTarget.currentTime >= selectedMoment.end_seconds) {
                  event.currentTarget.pause()
                  event.currentTarget.currentTime = selectedMoment.end_seconds
                }
              }}
              onError={() => setError("Não foi possível reproduzir o arquivo original deste vídeo.")}
            />
            {selectedMoment && (
              <p className="text-xs text-muted-foreground">
                Reprodução limitada ao trecho {timestamp(selectedMoment.start_seconds)}–{timestamp(selectedMoment.end_seconds)}.
              </p>
            )}
          </section>
        )}
        {error && <p role="alert" className="rounded-md border border-destructive/40 px-3 py-2 text-sm text-destructive">{error}</p>}
        {loading ? (
          <p className="text-sm text-muted-foreground">Carregando momentos…</p>
        ) : moments.length === 0 ? (
          <p className="rounded-md border border-dashed p-4 text-sm text-muted-foreground">Nenhum momento editorial cadastrado neste vídeo.</p>
        ) : (
          <ol className="space-y-2">
            {moments.map((moment) => (
              <li key={moment.id} className="flex flex-wrap items-start justify-between gap-3 rounded-md border p-3">
                <div className="min-w-0">
                  <p className="font-medium">{moment.title || moment.category}</p>
                  <p className="text-xs text-muted-foreground">{moment.category} · {timestamp(moment.start_seconds)}–{timestamp(moment.end_seconds)} · {moment.origin === "manual" ? "Manual" : moment.origin} · {moment.status === "active" ? "Ativo" : "Arquivado"}</p>
                  {moment.description && <p className="mt-1 text-sm">{moment.description}</p>}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {moment.status === "active" && (
                    <>
                      <Button type="button" size="sm" variant="outline" onClick={() => { setError(""); setSelectedMoment(moment); setPlayerOpen(true) }}>
                        <Play className="mr-1 size-3" /> Assistir
                      </Button>
                      <Button type="button" size="sm" variant="outline" onClick={() => beginEdit(moment)}>
                        <Edit className="mr-1 size-3" /> Editar
                      </Button>
                    </>
                  )}
                  <Button type="button" size="sm" variant="outline" onClick={() => void changeStatus(moment)}>
                    {moment.status === "active" ? <><Archive className="mr-1 size-3" /> Arquivar</> : <><RotateCcw className="mr-1 size-3" /> Restaurar</>}
                  </Button>
                </div>
              </li>
            ))}
          </ol>
        )}
        <form onSubmit={(event) => void submit(event)} className="space-y-3 border-t pt-4">
          <div className="flex items-center gap-2 text-sm font-medium">
            {editingId ? <><Edit className="size-4" /> Editar momento</> : <><Plus className="size-4" /> Registrar momento manual</>}
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="space-y-1 text-sm">
              <span>Categoria</span>
              <select className="h-10 w-full rounded-md border bg-background px-3" value={category} onChange={(event) => setCategory(event.target.value)}>
                {CATEGORIES.map((item) => <option key={item} value={item}>{item}</option>)}
              </select>
            </label>
            <label className="space-y-1 text-sm">
              <span>Título (opcional)</span>
              <Input value={title} onChange={(event) => setTitle(event.target.value)} placeholder="Ex.: Mirante na serra" maxLength={160} />
            </label>
            <label className="space-y-1 text-sm">
              <span>Início (segundos)</span>
              <Input type="number" min="0" step="0.1" value={start} onChange={(event) => setStart(event.target.value)} />
            </label>
            <label className="space-y-1 text-sm">
              <span>Fim (segundos)</span>
              <Input type="number" min="0" step="0.1" max={duration ?? undefined} value={end} onChange={(event) => setEnd(event.target.value)} />
            </label>
          </div>
          <label className="block space-y-1 text-sm">
            <span>Descrição (opcional)</span>
            <Input value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Contexto ou observação" maxLength={1000} />
          </label>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="flex items-center gap-1 text-xs text-muted-foreground"><Clock3 className="size-3" /> {duration == null ? "Duração não informada" : `Duração: ${timestamp(duration)}`}</p>
            <Button type="submit" disabled={saving || !validInterval || !category.trim()}>
              {saving ? "Salvando…" : editingId ? "Salvar alterações" : "Salvar momento"}
            </Button>
            {editingId && <Button type="button" variant="ghost" onClick={resetForm}><X className="mr-1 size-4" /> Cancelar edição</Button>}
          </div>
          {!validInterval && <p className="text-xs text-destructive">Informe um intervalo válido dentro da duração do vídeo.</p>}
        </form>
      </CardContent>
    </Card>
  )
}
