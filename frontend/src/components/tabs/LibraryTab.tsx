import { useEffect, useMemo, useRef, useState } from "react"
import {
  Check,
  ChevronRight,
  Clock3,
  Film,
  FolderOpen,
  LoaderCircle,
  RotateCcw,
  Save,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Separator } from "@/components/ui/separator"
import { Textarea } from "@/components/ui/textarea"
import { basename, fileSrc, isTauri } from "@/lib/files"
import {
  approveMoment,
  getLibraryVideoStreamUrl,
  getLibraryTripVideos,
  getLibraryTrips,
  getUnorganizedLibraryVideos,
  getMoment,
  getVideoMoments,
  rejectMoment,
  reopenMoment,
  reviseMoment,
  type LibraryMoment,
  type LibraryMomentDetail,
  type LibraryTrip,
  type LibraryVideo,
} from "@/lib/api"
import {
  createMomentPlaybackController,
  isValidPlaybackRange,
  playbackRangeFromInputs,
  type MomentPlaybackController,
  type PlaybackMode,
  type PlaybackRange,
} from "@/lib/momentPlayback"
import { toast } from "sonner"

type Source = "unorganized" | `trip:${string}`

function formatTime(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return "—"
  const total = Math.max(0, Math.floor(seconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  return hours
    ? `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`
    : `${minutes}:${String(secs).padStart(2, "0")}`
}

function statusLabel(status: string): string {
  if (status === "approved") return "Aprovado"
  if (status === "rejected") return "Rejeitado"
  return "Pendente"
}

function statusVariant(status: string): "default" | "secondary" | "destructive" | "outline" {
  if (status === "approved") return "default"
  if (status === "rejected") return "destructive"
  return "secondary"
}

export function LibraryTab() {
  const [trips, setTrips] = useState<LibraryTrip[]>([])
  const [source, setSource] = useState<Source>("unorganized")
  const [videos, setVideos] = useState<LibraryVideo[]>([])
  const [selectedVideoId, setSelectedVideoId] = useState("")
  const [moments, setMoments] = useState<LibraryMoment[]>([])
  const [selectedMomentId, setSelectedMomentId] = useState("")
  const [detail, setDetail] = useState<LibraryMomentDetail | null>(null)
  const [start, setStart] = useState("")
  const [end, setEnd] = useState("")
  const [title, setTitle] = useState("")
  const [categories, setCategories] = useState("")
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [playbackMode, setPlaybackMode] = useState<PlaybackMode>("full")
  const [playbackRange, setPlaybackRange] = useState<PlaybackRange | null>(null)
  const [playerDuration, setPlayerDuration] = useState(0)
  const playerRef = useRef<HTMLVideoElement | null>(null)
  const playbackControllerRef = useRef<MomentPlaybackController | null>(null)

  const selectedVideo = useMemo(
    () => videos.find((video) => video.id === selectedVideoId) ?? null,
    [videos, selectedVideoId],
  )
  const videoUrl = selectedVideo
    ? isTauri()
      ? fileSrc(selectedVideo.original_path)
      : getLibraryVideoStreamUrl(selectedVideo.id)
    : null
  const rejected = detail?.review_status === "rejected"

  const setMode = (mode: PlaybackMode) => {
    playbackControllerRef.current?.setMode(mode)
    setPlaybackMode(mode)
  }

  const setRange = (range: PlaybackRange | null) => {
    const validRange = isValidPlaybackRange(range) ? range : null
    playbackControllerRef.current?.setRange(validRange)
    setPlaybackRange(validRange)
  }

  const positionPlayer = (seconds: number) => {
    playbackControllerRef.current?.seek(seconds)
  }

  const setEditedRange = (nextStart: string, nextEnd: string) => {
    const range = playbackRangeFromInputs(nextStart, nextEnd)
    setRange(range)
    if (!range && playbackMode === "review") setMode("full")
  }

  const reviewSelectedMoment = () => {
    const range = playbackRange
      ?? playbackRangeFromInputs(start, end)
    if (!isValidPlaybackRange(range)) return
    setMode("review")
    setRange(range)
    positionPlayer(range.start)
  }

  const repeatMoment = () => {
    if (!playbackControllerRef.current || !playbackRange) return
    setMode("review")
    void playbackControllerRef.current.repeat()?.catch(() => undefined)
  }

  useEffect(() => {
    let alive = true
    void getLibraryTrips()
      .then((result) => {
        if (alive) setTrips(result.trips)
      })
      .catch((error: Error) => {
        if (alive) toast.error(error.message || "Não foi possível carregar as viagens")
      })
    return () => { alive = false }
  }, [])

  useEffect(() => {
    let alive = true
    setLoading(true)
    const request = source === "unorganized"
      ? getUnorganizedLibraryVideos()
      : getLibraryTripVideos(source.slice(5))
    void request
      .then((result) => {
        if (!alive) return
        setVideos(result.videos)
        setSelectedVideoId((current) =>
          result.videos.some((video) => video.id === current)
            ? current
            : result.videos[0]?.id ?? "",
        )
      })
      .catch((error: Error) => {
        if (alive) {
          setVideos([])
          setSelectedVideoId("")
          toast.error(error.message || "Não foi possível carregar os vídeos")
        }
      })
      .finally(() => alive && setLoading(false))
    return () => { alive = false }
  }, [source])

  useEffect(() => {
    let alive = true
    setMoments([])
    setSelectedMomentId("")
    setDetail(null)
    if (!selectedVideoId) return
    void getVideoMoments(selectedVideoId)
      .then((result) => {
        if (!alive) return
        setMoments(result.moments)
        setSelectedMomentId(result.moments[0]?.id ?? "")
      })
      .catch((error: Error) => {
        if (alive) toast.error(error.message || "Não foi possível carregar os momentos")
      })
    return () => { alive = false }
  }, [selectedVideoId])

  useEffect(() => {
    const player = playerRef.current
    if (!player) return
    const controller = createMomentPlaybackController(
      player,
      setPlayerDuration,
    )
    playbackControllerRef.current = controller
    return () => {
      controller.destroy()
      if (playbackControllerRef.current === controller) {
        playbackControllerRef.current = null
      }
    }
  }, [selectedVideoId])

  useEffect(() => {
    setMode("full")
    setRange(null)
    setPlayerDuration(0)
  }, [selectedVideoId])

  useEffect(() => {
    let alive = true
    setDetail(null)
    const selected = moments.find((moment) => moment.id === selectedMomentId)
    if (!selectedMomentId || selected?.video_id !== selectedVideoId) {
      setRange(null)
      setMode("full")
      return
    }

    const selectedVersion = selected.current_version
    if (selectedVersion) {
      const range = {
        start: selectedVersion.current_start_seconds,
        end: selectedVersion.current_end_seconds,
      }
      if (isValidPlaybackRange(range)) {
        setRange(range)
        setMode("review")
        positionPlayer(range.start)
      }
    } else {
      setRange(null)
      setMode("full")
    }

    void getMoment(selectedMomentId)
      .then((result) => {
        if (!alive) return
        const moment = result.moment
        setDetail(moment)
        const currentStart = moment.current_version?.current_start_seconds
        const currentEnd = moment.current_version?.current_end_seconds
        setStart(String(currentStart ?? ""))
        setEnd(String(currentEnd ?? ""))
        if (currentStart != null && currentEnd != null) {
          const range = { start: currentStart, end: currentEnd }
          if (isValidPlaybackRange(range)) {
            setRange(range)
            setMode("review")
            positionPlayer(range.start)
          } else {
            setRange(null)
            setMode("full")
          }
        } else {
          setRange(null)
          setMode("full")
        }
        setTitle(moment.current_version?.current_title ?? "")
        setCategories(
          moment.categories
            .sort((a, b) => a.role === "primary" ? -1 : b.role === "primary" ? 1 : 0)
            .map((item) => item.category)
            .join(", "),
        )
      })
      .catch((error: Error) => {
        if (alive) toast.error(error.message || "Não foi possível abrir o momento")
      })
    return () => { alive = false }
  }, [moments, selectedMomentId, selectedVideoId])

  const refreshMoments = async (keepId = selectedMomentId) => {
    if (!selectedVideoId) return
    const result = await getVideoMoments(selectedVideoId)
    setMoments(result.moments)
    const nextId = result.moments.some((item) => item.id === keepId)
      ? keepId
      : result.moments[0]?.id ?? ""
    setSelectedMomentId(nextId)
    if (nextId) {
      const refreshed = await getMoment(nextId)
      setDetail(refreshed.moment)
    } else {
      setDetail(null)
    }
  }

  const seekTo = (seconds: number) => {
    const controller = playbackControllerRef.current
    if (!controller || !Number.isFinite(seconds)) return
    controller.seek(seconds)
    void controller.play().catch(() => undefined)
  }

  const save = async () => {
    if (!detail || rejected) return
    const first = Number(start)
    const last = Number(end)
    if (!Number.isFinite(first) || !Number.isFinite(last) || first < 0 || last <= first) {
      toast.error("Informe um intervalo válido: início maior ou igual a zero e fim maior que início.")
      return
    }
    const categoryNames = [...new Set(categories.split(",").map((item) => item.trim()).filter(Boolean))]
    if (!categoryNames.length) {
      toast.error("Informe ao menos uma categoria.")
      return
    }
    setSaving(true)
    try {
      await reviseMoment(detail.id, {
        start_seconds: first,
        end_seconds: last,
        title: title.trim(),
        categories: categoryNames.map((category, index) => ({
          category,
          role: index === 0 ? "primary" : "secondary",
        })),
      })
      await refreshMoments(detail.id)
      toast.success("Revisão salva em uma nova versão.")
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Não foi possível salvar a revisão")
    } finally {
      setSaving(false)
    }
  }

  const review = async (action: "approve" | "reject" | "reopen") => {
    if (!detail) return
    setSaving(true)
    try {
      if (action === "approve") await approveMoment(detail.id)
      else if (action === "reject") await rejectMoment(detail.id)
      else await reopenMoment(detail.id)
      await refreshMoments(detail.id)
      toast.success(
        action === "approve" ? "Momento aprovado."
          : action === "reject" ? "Momento rejeitado."
            : "Momento reaberto para revisão.",
      )
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Não foi possível atualizar a revisão")
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold">Biblioteca de momentos</h2>
          <p className="text-sm text-muted-foreground">
            Confira os trechos sugeridos, ajuste o que for necessário e registre sua decisão.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <FolderOpen className="size-4 text-muted-foreground" />
          <select
            aria-label="Origem dos vídeos"
            value={source}
            onChange={(event) => setSource(event.target.value as Source)}
            className="h-9 max-w-64 rounded-md border border-input bg-background px-3 text-sm"
          >
            <option value="unorganized">Não organizados</option>
            {trips.map((trip) => (
              <option key={trip.id} value={`trip:${trip.id}`}>{trip.name}</option>
            ))}
          </select>
        </div>
      </div>

      <div className="grid min-h-[560px] gap-4 xl:grid-cols-[250px_minmax(0,1fr)]">
        <Card className="min-h-0">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">
              Vídeos <span className="font-normal text-muted-foreground">({videos.length})</span>
            </CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <ScrollArea className="h-[500px] px-2 pb-3">
              {loading ? (
                <div className="flex items-center gap-2 p-3 text-sm text-muted-foreground">
                  <LoaderCircle className="size-4 animate-spin" /> Carregando…
                </div>
              ) : videos.length ? videos.map((video) => (
                <button
                  key={video.id}
                  onClick={() => setSelectedVideoId(video.id)}
                  className={`mb-1 flex w-full items-start gap-2 rounded-md p-2 text-left text-sm transition-colors hover:bg-accent ${selectedVideoId === video.id ? "bg-accent" : ""}`}
                >
                  <Film className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium">{video.display_name || basename(video.original_path)}</span>
                    <span className="text-xs text-muted-foreground">
                      {video.duration ? formatTime(video.duration) : "Duração indisponível"}
                    </span>
                  </span>
                  {selectedVideoId === video.id && <ChevronRight className="mt-0.5 size-4 shrink-0" />}
                </button>
              )) : (
                <p className="p-3 text-sm text-muted-foreground">
                  Nenhum vídeo cadastrado nesta área da Biblioteca.
                </p>
              )}
            </ScrollArea>
          </CardContent>
        </Card>

        <div className="min-w-0 space-y-4">
          {!selectedVideo ? (
            <Card><CardContent className="p-6 text-sm text-muted-foreground">
              Selecione um vídeo para consultar os momentos. Vídeos adicionados à lista de execução não são automaticamente cadastrados na Biblioteca.
            </CardContent></Card>
          ) : (
            <>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="truncate text-sm" title={selectedVideo.original_path}>
                    {selectedVideo.display_name || basename(selectedVideo.original_path)}
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  {videoUrl ? (
                    <video
                      ref={playerRef}
                      key={selectedVideo.id}
                      src={videoUrl}
                      controls
                      preload="metadata"
                      className="max-h-[360px] w-full rounded-md bg-black"
                    />
                  ) : (
                    <div className="rounded-md border border-dashed p-4 text-sm text-muted-foreground">
                      Não foi possível acessar o arquivo deste vídeo.
                      <p className="mt-2 break-all font-mono text-xs">{selectedVideo.original_path}</p>
                    </div>
                  )}
                  {videoUrl && (
                    <div className="mt-3 space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="inline-flex rounded-md border p-1" aria-label="Modo de reprodução">
                          <Button
                            type="button"
                            size="sm"
                            variant={playbackMode === "review" ? "secondary" : "ghost"}
                            aria-pressed={playbackMode === "review"}
                            onClick={reviewSelectedMoment}
                            disabled={!playbackRange}
                          >
                            Revisar momento
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant={playbackMode === "full" ? "secondary" : "ghost"}
                            aria-pressed={playbackMode === "full"}
                            onClick={() => {
                              setMode("full")
                            }}
                          >
                            Assistir vídeo completo
                          </Button>
                        </div>
                        <Badge variant={playbackMode === "review" ? "default" : "outline"}>
                          {playbackMode === "review" ? "Revisar momento" : "Vídeo completo"}
                        </Badge>
                      </div>
                      {playbackMode === "review" && playbackRange && (
                        <div className="space-y-2 rounded-md border bg-muted/30 p-3">
                          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                            <span>Início: <strong>{formatTime(playbackRange.start)}</strong></span>
                            <span>Fim: <strong>{formatTime(playbackRange.end)}</strong></span>
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              onClick={repeatMoment}
                            >
                              <RotateCcw className="mr-1 size-3.5" /> Repetir momento
                            </Button>
                          </div>
                          {playerDuration > 0 && (
                            <div
                              role="img"
                              aria-label={`Intervalo do momento: ${formatTime(playbackRange.start)} a ${formatTime(playbackRange.end)}`}
                              className="relative h-2 overflow-hidden rounded-full bg-muted"
                            >
                              <div
                                className="absolute inset-y-0 rounded-full bg-primary"
                                style={{
                                  left: `${Math.min(100, playbackRange.start / playerDuration * 100)}%`,
                                  width: `${Math.max(0, Math.min(100, (playbackRange.end - playbackRange.start) / playerDuration * 100))}%`,
                                }}
                              />
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </CardContent>
              </Card>

              <div className="grid gap-4 lg:grid-cols-[minmax(220px,0.8fr)_minmax(0,1.2fr)]">
                <Card className="min-h-0">
                  <CardHeader className="pb-2">
                    <CardTitle className="text-sm">
                      Momentos sugeridos <span className="font-normal text-muted-foreground">({moments.length})</span>
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="p-0">
                    <ScrollArea className="h-[360px] px-2 pb-3">
                      {moments.length ? moments.map((moment) => (
                        <button
                          key={moment.id}
                          onClick={() => setSelectedMomentId(moment.id)}
                          className={`mb-1 w-full rounded-md p-2 text-left transition-colors hover:bg-accent ${selectedMomentId === moment.id ? "bg-accent" : ""}`}
                        >
                          <span className="flex items-center justify-between gap-2">
                            <span className="truncate text-sm font-medium">{moment.current_version?.current_title || "Momento sem título"}</span>
                            <Badge variant={statusVariant(moment.review_status)}>{statusLabel(moment.review_status)}</Badge>
                          </span>
                          <span className="mt-1 block text-xs text-muted-foreground">
                            {formatTime(moment.current_version?.current_start_seconds)} – {formatTime(moment.current_version?.current_end_seconds)}
                          </span>
                        </button>
                      )) : (
                        <p className="p-3 text-sm text-muted-foreground">
                          Nenhum momento cadastrado para este vídeo.
                        </p>
                      )}
                    </ScrollArea>
                  </CardContent>
                </Card>

                <Card className="min-w-0">
                  <CardHeader className="pb-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <CardTitle className="text-sm">Revisão do momento</CardTitle>
                      {detail && <Badge variant={statusVariant(detail.review_status)}>{statusLabel(detail.review_status)}</Badge>}
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-3">
                    {!detail ? (
                      <p className="text-sm text-muted-foreground">
                        {moments.length ? "Selecione um momento para revisar." : "As sugestões aparecerão aqui quando houver momentos gerados para este vídeo."}
                      </p>
                    ) : (
                      <>
                        <div className="grid grid-cols-2 gap-3">
                          <div className="space-y-1">
                            <Label htmlFor="moment-start">Início (segundos)</Label>
                            <Input
                              id="moment-start"
                              type="number"
                              min="0"
                              step="0.1"
                              value={start}
                              disabled={rejected || saving}
                              onChange={(event) => {
                                const nextStart = event.target.value
                                setStart(nextStart)
                                setEditedRange(nextStart, end)
                              }}
                            />
                            <Button variant="ghost" size="sm" className="h-7 px-1 text-xs" onClick={() => seekTo(Number(start))}>
                              <Clock3 className="mr-1 size-3" /> Ir ao início
                            </Button>
                          </div>
                          <div className="space-y-1">
                            <Label htmlFor="moment-end">Fim (segundos)</Label>
                            <Input
                              id="moment-end"
                              type="number"
                              min="0"
                              step="0.1"
                              value={end}
                              disabled={rejected || saving}
                              onChange={(event) => {
                                const nextEnd = event.target.value
                                setEnd(nextEnd)
                                setEditedRange(start, nextEnd)
                              }}
                            />
                            <Button variant="ghost" size="sm" className="h-7 px-1 text-xs" onClick={() => seekTo(Number(end))}>
                              <Clock3 className="mr-1 size-3" /> Ir ao fim
                            </Button>
                          </div>
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor="moment-title">Título</Label>
                          <Input id="moment-title" value={title} disabled={rejected || saving} onChange={(event) => setTitle(event.target.value)} />
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor="moment-categories">Categorias</Label>
                          <Textarea
                            id="moment-categories"
                            rows={2}
                            value={categories}
                            disabled={rejected || saving}
                            onChange={(event) => setCategories(event.target.value)}
                            placeholder="Ex.: paisagem, curva, cidade"
                          />
                          <p className="text-xs text-muted-foreground">Separe as categorias por vírgula. A primeira será a categoria principal.</p>
                        </div>
                        <div className="rounded-md bg-muted/50 p-3 text-xs text-muted-foreground">
                          <p>Trecho observado: {formatTime(detail.current_version?.observed_start_seconds)} – {formatTime(detail.current_version?.observed_end_seconds)}</p>
                          <p>Sugestão original: {formatTime(detail.current_version?.suggested_start_seconds)} – {formatTime(detail.current_version?.suggested_end_seconds)}</p>
                          <p>Versão atual: {detail.current_version?.version_number ?? "—"}</p>
                        </div>
                        <div className="flex flex-wrap gap-2">
                          {!rejected && (
                            <Button size="sm" onClick={() => void save()} disabled={saving}>
                              {saving ? <LoaderCircle className="mr-1 size-3.5 animate-spin" /> : <Save className="mr-1 size-3.5" />}
                              Salvar revisão
                            </Button>
                          )}
                          {detail.review_status === "pending_review" && (
                            <>
                              <Button size="sm" variant="secondary" onClick={() => void review("approve")} disabled={saving}>
                                <ThumbsUp className="mr-1 size-3.5" /> Aprovar
                              </Button>
                              <Button size="sm" variant="destructive" onClick={() => void review("reject")} disabled={saving}>
                                <ThumbsDown className="mr-1 size-3.5" /> Rejeitar
                              </Button>
                            </>
                          )}
                          {rejected && (
                            <Button size="sm" variant="secondary" onClick={() => void review("reopen")} disabled={saving}>
                              <RotateCcw className="mr-1 size-3.5" /> Reabrir para revisão
                            </Button>
                          )}
                          {detail.review_status === "approved" && (
                            <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                              <Check className="size-3.5" /> Decisão humana preservada
                            </span>
                          )}
                        </div>
                        <Separator />
                        <div className="space-y-2">
                          <h3 className="text-sm font-medium">Evidências ({detail.evidence.length})</h3>
                          {detail.evidence.length ? detail.evidence.map((evidence) => (
                            <div key={evidence.id} className="rounded-md border p-2 text-xs">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-medium">{evidence.event_type} · {evidence.source}</span>
                                <Badge variant="outline">{evidence.state}</Badge>
                              </div>
                              <div className="mt-1 flex flex-wrap items-center gap-2 text-muted-foreground">
                                <button className="underline underline-offset-2" onClick={() => seekTo(evidence.timestamp_seconds)}>
                                  {formatTime(evidence.timestamp_seconds)} · ir ao ponto
                                </button>
                                <span>Confiança: {evidence.confidence == null ? "não informada" : `${Math.round(evidence.confidence * 100)}%`}</span>
                              </div>
                              {Object.keys(evidence.details).length > 0 && (
                                <pre className="mt-2 whitespace-pre-wrap break-words text-[11px] text-muted-foreground">
                                  {JSON.stringify(evidence.details, null, 2)}
                                </pre>
                              )}
                            </div>
                          )) : <p className="text-xs text-muted-foreground">Este momento não possui evidências detalhadas.</p>}
                        </div>
                        {detail.history.length > 0 && (
                          <div className="space-y-1">
                            <h3 className="text-sm font-medium">Histórico</h3>
                            {detail.history.map((entry) => (
                              <p key={entry.id} className="text-xs text-muted-foreground">
                                {entry.action} · {entry.actor} · {new Date(entry.created_at).toLocaleString()}
                              </p>
                            ))}
                          </div>
                        )}
                      </>
                    )}
                  </CardContent>
                </Card>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
