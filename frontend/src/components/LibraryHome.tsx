import { useEffect, useMemo, useState } from "react"
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  ChevronRight,
  Clock3,
  Film,
  Inbox,
  Map,
  RefreshCw,
  Search,
  Star,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { LibraryMomentsPanel } from "@/components/LibraryMomentsPanel"
import {
  getAllLibraryVideos,
  getLibraryTripVideos,
  getLibraryTrips,
  getLibraryVideo,
  getUnorganizedLibraryVideos,
  type LibraryTrip,
  type LibraryVideo,
  type LibraryVideoDetails,
} from "@/lib/api"

type Props = {
  onOpenTools: () => void
}

function formatDate(value: string | null): string {
  if (!value) return "Data não informada"
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat("pt-BR", { dateStyle: "medium" }).format(date)
}

function formatDuration(seconds: number | null): string {
  if (seconds == null || !Number.isFinite(seconds)) return "Duração desconhecida"
  const total = Math.max(0, Math.floor(seconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  return hours
    ? `${hours}h ${String(minutes).padStart(2, "0")}min`
    : `${minutes}min ${String(secs).padStart(2, "0")}s`
}

function formatFileSize(bytes: number | null): string {
  if (bytes == null || !Number.isFinite(bytes) || bytes < 0) return "Tamanho desconhecido"
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

function VideoMetadata({ video }: { video: LibraryVideo }) {
  const fields = [
    ["Duração", formatDuration(video.duration)],
    ["Resolução", video.width && video.height ? `${video.width} × ${video.height}` : "Desconhecida"],
    ["Taxa de quadros", video.fps ? `${video.fps.toFixed(2)} fps` : "Desconhecida"],
    ["Tamanho do arquivo", formatFileSize(video.file_size)],
  ]
  return (
    <Card>
      <CardHeader><CardTitle className="text-base">Informações do vídeo original</CardTitle></CardHeader>
      <CardContent className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        {fields.map(([label, value]) => (
          <div key={label} className="min-w-0">
            <p className="text-xs text-muted-foreground">{label}</p>
            <p className="mt-1 text-sm font-medium tabular-nums">{value}</p>
          </div>
        ))}
      </CardContent>
    </Card>
  )
}

function CoverageSummary({ coverage }: { coverage: Record<string, unknown> | null }) {
  if (!coverage || Object.keys(coverage).length === 0) return null
  return (
    <Card>
      <CardHeader><CardTitle className="text-base">Áreas cobertas pela análise</CardTitle></CardHeader>
      <CardContent className="flex flex-wrap gap-2">
        {Object.entries(coverage).map(([name, state]) => (
          <span key={name} className="rounded-full border px-3 py-1 text-xs">
            {name.replaceAll("_", " ")}: {String(state)}
          </span>
        ))}
      </CardContent>
    </Card>
  )
}

function displayName(video: LibraryVideo): string {
  return video.display_name || video.original_path.split(/[\\/]/).pop() || video.id
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function numericSeries(value: unknown): number[] {
  return Array.isArray(value) ? value.filter((item): item is number => typeof item === "number" && Number.isFinite(item)) : []
}

function formatTime(seconds: number): string {
  const safe = Math.max(0, seconds)
  const minutes = Math.floor(safe / 60)
  return `${String(minutes).padStart(2, "0")}:${(safe - minutes * 60).toFixed(1).padStart(4, "0")}`
}

function TechnicalTimeline({ data, duration }: { data: Record<string, unknown> | null; duration: number | null }) {
  if (!data || !duration || duration <= 0) return null
  const scenes = Array.isArray(data.scenes) ? data.scenes.map(asRecord).filter((item): item is Record<string, unknown> => item !== null) : []
  const events = numericSeries(data.motion_events)
  const peaks = numericSeries(data.motion_peaks)
  const stops = numericSeries(data.motion_stops)
  const position = (time: number) => Math.min(100, Math.max(0, time / duration * 100))
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Linha do tempo técnica</CardTitle>
        <p className="text-xs text-muted-foreground">Cenas e sinais de movimento da análise automática. Não representam detecção de fogo ou fumaça.</p>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex justify-between text-xs tabular-nums text-muted-foreground"><span>00:00</span><span>{formatTime(duration)}</span></div>
        <div className="relative h-12 overflow-hidden rounded-md border bg-muted/30" aria-label="Linha do tempo de cenas e movimento">
          {scenes.map((scene, index) => {
            const start = typeof scene.start === "number" ? scene.start : 0
            const end = typeof scene.end === "number" ? scene.end : start
            return <div key={index} className="absolute inset-y-0 border-r border-primary/50 bg-primary/15" style={{ left: `${position(start)}%`, width: `${Math.max(0, position(end) - position(start))}%` }} title={`Cena ${index + 1}: ${formatTime(start)}–${formatTime(end)}`} />
          })}
          {events.map((time, index) => <span key={index} className="absolute bottom-1 h-3 w-px bg-foreground/50" style={{ left: `${position(time)}%` }} title={`Movimento: ${formatTime(time)}`} />)}
          {peaks.map((time, index) => <span key={`p${index}`} className="absolute top-1 h-3 w-1.5 -translate-x-1/2 rounded-sm bg-amber-500" style={{ left: `${position(time)}%` }} title={`Pico: ${formatTime(time)}`} />)}
          {stops.map((time, index) => <span key={`s${index}`} className="absolute bottom-1 h-2 w-1 -translate-x-1/2 rounded-sm bg-sky-500" style={{ left: `${position(time)}%` }} title={`Parada: ${formatTime(time)}`} />)}
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-2 text-xs text-muted-foreground">
          <span>■ Cenas: {scenes.length}</span><span>│ Movimento: {events.length}</span><span className="text-amber-600">■ Picos: {peaks.length}</span><span className="text-sky-600">■ Paradas: {stops.length}</span>
        </div>
      </CardContent>
    </Card>
  )
}

function countItems(value: unknown): number | null {
  return Array.isArray(value) ? value.length : null
}

function AnalysisSummary({ data }: { data: Record<string, unknown> | null }) {
  if (!data) return null
  const timeline = asRecord(data.event_timeline)
  const transcript = asRecord(data.transcript)
  const audio = asRecord(data.audio)
  const cards = [
    { label: "Cenas identificadas", value: countItems(data.scenes) },
    { label: "Segmentos de transcrição", value: countItems(transcript?.segments) },
    { label: "Observações temporais", value: countItems(timeline?.observations) },
    { label: "Candidatos a eventos", value: countItems(timeline?.candidates) },
    { label: "Ações reconhecidas", value: countItems(data.actions) },
    { label: "Objetos reconhecidos", value: countItems(data.objects) },
  ].filter((item): item is { label: string; value: number } => item.value !== null)
  const scenes = Array.isArray(data.scenes)
    ? data.scenes.map(asRecord).filter((item): item is Record<string, unknown> => item !== null)
    : []
  const waveform = countItems(audio?.waveform)
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Resumo do que a análise encontrou</CardTitle>
        <p className="text-xs text-muted-foreground">
          Contagens dos dados efetivamente registrados. Zero significa que essa análise não produziu registros nessa seção; não prova que o acontecimento não ocorreu.
        </p>
      </CardHeader>
      <CardContent className="space-y-4">
        {cards.length > 0 ? (
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            {cards.map((item) => (
              <div key={item.label} className="rounded-md border p-3">
                <p className="text-xs text-muted-foreground">{item.label}</p>
                <p className="mt-1 text-2xl font-semibold tabular-nums">{item.value}</p>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">A análise não contém contagens reconhecíveis para exibir.</p>
        )}
        {waveform !== null && (
          <p className="text-sm text-muted-foreground">Forma de onda de áudio: {waveform.toLocaleString("pt-BR")} amostras.</p>
        )}
        {scenes.length > 0 && (
          <div className="space-y-2">
            <h4 className="text-sm font-medium">Trechos de cena</h4>
            <ol className="space-y-1">
              {scenes.map((scene, index) => {
                const start = typeof scene.start === "number" ? scene.start : null
                const end = typeof scene.end === "number" ? scene.end : null
                return (
                  <li key={index} className="flex justify-between gap-3 rounded bg-muted/40 px-3 py-2 text-sm">
                    <span>Cena {index + 1}</span>
                    <span className="tabular-nums text-muted-foreground">
                      {start === null || end === null ? "Tempo indisponível" : `${formatTime(start)} – ${formatTime(end)}`}
                    </span>
                  </li>
                )
              })}
            </ol>
          </div>
        )}
      </CardContent>
    </Card>
  )
}

function AnalysisStatus({ status }: { status: LibraryVideoDetails["analysis_status"] }) {
  const labels = {
    not_analyzed: "Ainda não analisado",
    available: "Análise disponível",
    invalid: "Análise inválida",
    unavailable: "Análise indisponível",
  }
  const Icon = status === "available" ? CheckCircle2 : status === "not_analyzed" ? Clock3 : AlertCircle
  return (
    <span className="inline-flex items-center gap-2 rounded-full border px-3 py-1 text-sm">
      <Icon className="size-4" />
      {labels[status]}
    </span>
  )
}

export function LibraryHome({ onOpenTools }: Props) {
  const [trips, setTrips] = useState<LibraryTrip[]>([])
  const [unorganized, setUnorganized] = useState<LibraryVideo[]>([])
  const [allVideos, setAllVideos] = useState<LibraryVideo[]>([])
  const [tripVideos, setTripVideos] = useState<LibraryVideo[]>([])
  const [selectedTrip, setSelectedTrip] = useState<LibraryTrip | null>(null)
  const [selectedVideo, setSelectedVideo] = useState<LibraryVideoDetails | null>(null)
  const [query, setQuery] = useState("")
  const [loading, setLoading] = useState(true)
  const [detailLoading, setDetailLoading] = useState(false)
  const [error, setError] = useState("")

  const refresh = async () => {
    setLoading(true)
    setError("")
    try {
      const [tripResult, unorganizedResult, videoResult] = await Promise.all([
        getLibraryTrips(),
        getUnorganizedLibraryVideos(),
        getAllLibraryVideos(),
      ])
      setTrips(tripResult.trips)
      setUnorganized(unorganizedResult.videos)
      setAllVideos(videoResult.videos)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Não foi possível carregar a biblioteca.")
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void refresh()
  }, [])

  const filteredTrips = useMemo(() => {
    const normalized = query.trim().toLocaleLowerCase("pt-BR")
    if (!normalized) return trips
    return trips.filter((trip) =>
      [trip.name, trip.notes, trip.date_start, trip.date_end]
        .some((value) => value?.toLocaleLowerCase("pt-BR").includes(normalized)),
    )
  }, [query, trips])

  const filteredAllVideos = useMemo(() => {
    const normalized = query.trim().toLocaleLowerCase("pt-BR")
    if (!normalized) return []
    return allVideos.filter((video) =>
      [displayName(video), video.original_path]
        .some((value) => value.toLocaleLowerCase("pt-BR").includes(normalized)),
    )
  }, [allVideos, query])

  const filteredUnorganized = useMemo(() => {
    const normalized = query.trim().toLocaleLowerCase("pt-BR")
    if (!normalized) return unorganized
    return unorganized.filter((video) =>
      [displayName(video), video.original_path]
        .some((value) => value.toLocaleLowerCase("pt-BR").includes(normalized)),
    )
  }, [query, unorganized])

  const openTrip = async (trip: LibraryTrip) => {
    setSelectedTrip(trip)
    setSelectedVideo(null)
    setTripVideos([])
    setDetailLoading(true)
    setError("")
    try {
      const result = await getLibraryTripVideos(trip.id)
      setTripVideos(result.videos)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Não foi possível carregar os vídeos da viagem.")
    } finally {
      setDetailLoading(false)
    }
  }

  const openVideo = async (video: LibraryVideo) => {
    setSelectedVideo(null)
    setDetailLoading(true)
    setError("")
    try {
      setSelectedVideo(await getLibraryVideo(video.id))
    } catch (err) {
      setError(err instanceof Error ? err.message : "Não foi possível carregar os detalhes do vídeo.")
    } finally {
      setDetailLoading(false)
    }
  }

  const goBack = () => {
    if (selectedVideo) setSelectedVideo(null)
    else setSelectedTrip(null)
    setError("")
  }

  const analysis = asRecord(selectedVideo?.analysis_payload)
  const analysisData = asRecord(analysis?.payload) ?? analysis
  const analysisSections = analysisData
    ? Object.entries(analysisData).filter(([, value]) => value !== null && value !== undefined)
    : []

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-xs font-medium uppercase tracking-[0.18em] text-muted-foreground">
            Mototurismo
          </p>
          <h2 className="mt-1 text-2xl font-semibold tracking-tight">Biblioteca de viagens e momentos</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            Seu acervo de viagens, vídeos e análises em um só lugar.
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={() => void refresh()} disabled={loading}>
            <RefreshCw className={`mr-2 size-4 ${loading ? "animate-spin" : ""}`} />
            Atualizar
          </Button>
          <Button size="sm" onClick={onOpenTools}>Ferramentas de análise</Button>
        </div>
      </div>

      {error && (
        <div role="alert" className="rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm text-destructive">
          {error}
        </div>
      )}

      {selectedVideo ? (
        <section className="space-y-4">
          <Button variant="ghost" size="sm" onClick={goBack} className="-ml-2">
            <ArrowLeft className="mr-2 size-4" /> Voltar aos vídeos
          </Button>
          <div>
            <h3 className="text-xl font-semibold">{displayName(selectedVideo.video)}</h3>
            <p className="mt-1 break-all text-xs text-muted-foreground">{selectedVideo.video.original_path}</p>
          </div>
          <Card>
            <CardContent className="flex flex-wrap items-center justify-between gap-3 p-4">
              <div>
                <p className="text-sm text-muted-foreground">Estado da análise</p>
                <div className="mt-2"><AnalysisStatus status={selectedVideo.analysis_status} /></div>
              </div>
              {selectedVideo.snapshot && (
                <div className="text-right text-sm text-muted-foreground">
                  <p>Pipeline {selectedVideo.snapshot.pipeline_version}</p>
                  <p>Concluída em {formatDate(selectedVideo.snapshot.completed_at)}</p>
                </div>
              )}
            </CardContent>
          </Card>
          <VideoMetadata video={selectedVideo.video} />
          <LibraryMomentsPanel videoId={selectedVideo.video.id} duration={selectedVideo.video.duration} />
          <CoverageSummary coverage={asRecord(selectedVideo.snapshot?.coverage)} />
          {selectedVideo.analysis_status === "available" ? (
            <>
              <AnalysisSummary data={asRecord(analysisData)} />
              <TechnicalTimeline data={asRecord(analysisData)} duration={selectedVideo.video.duration} />
              <details className="rounded-lg border p-4">
                <summary className="cursor-pointer text-sm font-medium">Dados técnicos completos (avançado)</summary>
                <div className="mt-3 space-y-3">
                  {analysisSections.map(([key, value]) => (
                    <details key={key} className="rounded-md border p-3">
                      <summary className="cursor-pointer text-sm font-medium">{key.replaceAll("_", " ")}</summary>
                      <pre className="mt-3 max-h-96 overflow-auto whitespace-pre-wrap break-words rounded bg-muted/50 p-3 text-xs">
                        {JSON.stringify(value, null, 2)}
                      </pre>
                    </details>
                  ))}
                </div>
              </details>
            </>
          ) : (
            <Card>
              <CardHeader><CardTitle className="text-base">Análise do vídeo</CardTitle></CardHeader>
              <CardContent className="text-sm text-muted-foreground">
                {selectedVideo.analysis_status === "not_analyzed"
                  ? "Este vídeo ainda não possui análise registrada."
                  : "Os dados da análise não estão disponíveis ou não passaram pela validação."}
              </CardContent>
            </Card>
          )}
        </section>
      ) : selectedTrip ? (
        <section className="space-y-4">
          <Button variant="ghost" size="sm" onClick={goBack} className="-ml-2">
            <ArrowLeft className="mr-2 size-4" /> Todas as viagens
          </Button>
          <div>
            <h3 className="text-xl font-semibold">{selectedTrip.name}</h3>
            <p className="mt-1 text-sm text-muted-foreground">
              {formatDate(selectedTrip.date_start)}{selectedTrip.date_end ? ` — ${formatDate(selectedTrip.date_end)}` : ""}
            </p>
            {selectedTrip.notes && <p className="mt-2 text-sm">{selectedTrip.notes}</p>}
          </div>
          {detailLoading ? (
            <p className="py-8 text-center text-sm text-muted-foreground">Carregando vídeos…</p>
          ) : tripVideos.length === 0 ? (
            <p className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">Esta viagem ainda não tem vídeos associados.</p>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2">
              {tripVideos.map((video) => (
                <VideoRow key={video.id} video={video} onClick={() => void openVideo(video)} />
              ))}
            </div>
          )}
        </section>
      ) : (
        <>
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Buscar viagens ou vídeos pelo nome..."
              className="h-11 pl-9"
              aria-label="Buscar viagens ou vídeos"
            />
          </div>

          {query.trim() && (
            <section className="space-y-3" aria-live="polite">
              <div className="flex items-center justify-between">
                <h3 className="text-lg font-semibold">Resultados em todos os vídeos</h3>
                <span className="text-xs text-muted-foreground">{filteredAllVideos.length} encontrados</span>
              </div>
              {filteredAllVideos.length === 0 ? (
                <p className="rounded-lg border border-dashed p-5 text-center text-sm text-muted-foreground">
                  Nenhum vídeo corresponde à busca.
                </p>
              ) : (
                <div className="grid gap-3 sm:grid-cols-2">
                  {filteredAllVideos.map((video) => (
                    <VideoRow
                      key={video.id}
                      video={video}
                      context={video.trip_id ? trips.find((trip) => trip.id === video.trip_id)?.name ?? "Viagem associada" : "Não organizado"}
                      onClick={() => void openVideo(video)}
                    />
                  ))}
                </div>
              )}
            </section>
          )}

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <SummaryCard icon={<Map className="size-5" />} label="Viagens" value={trips.length} />
            <SummaryCard icon={<Film className="size-5" />} label="Originais" value="Preservados" />
            <button
              type="button"
              className="block w-full cursor-pointer rounded-lg text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              onClick={() => document.getElementById("unorganized-videos")?.scrollIntoView({ behavior: "smooth", block: "start" })}
              aria-label={`Abrir lista de vídeos não organizados: ${unorganized.length} vídeos`}
              title="Abrir a seção Não organizados"
            >
              <SummaryCard icon={<Inbox className="size-5" />} label="Não organizados · abrir lista" value={unorganized.length} />
            </button>
            <div aria-label="Momentos: funcionalidade em preparação" title="A curadoria de momentos será disponibilizada em uma próxima etapa.">
              <SummaryCard icon={<Film className="size-5" />} label="Momentos" value="Em preparação" />
            </div>
            <div aria-label="Favoritos: funcionalidade em preparação" title="A lista de favoritos será disponibilizada em uma próxima etapa.">
              <SummaryCard icon={<Star className="size-5" />} label="Favoritos" value="Em preparação" />
            </div>
          </div>

          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-lg font-semibold">Viagens</h3>
              <span className="text-xs text-muted-foreground">{filteredTrips.length} encontradas</span>
            </div>
            {loading ? (
              <p className="py-8 text-center text-sm text-muted-foreground">Carregando biblioteca…</p>
            ) : filteredTrips.length === 0 ? (
              <p className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
                {trips.length ? "Nenhuma viagem corresponde à busca." : "Nenhuma viagem cadastrada ainda."}
              </p>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2">
                {filteredTrips.map((trip) => (
                  <button key={trip.id} type="button" onClick={() => void openTrip(trip)} className="text-left">
                    <Card className="h-full transition-colors hover:border-primary/50">
                      <CardContent className="flex items-center justify-between gap-3 p-4">
                        <div className="min-w-0">
                          <p className="truncate font-medium">{trip.name}</p>
                          <p className="mt-1 text-xs text-muted-foreground">
                            {formatDate(trip.date_start)}{trip.date_end ? ` — ${formatDate(trip.date_end)}` : ""}
                          </p>
                        </div>
                        <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
                      </CardContent>
                    </Card>
                  </button>
                ))}
              </div>
            )}
          </section>

          <section id="unorganized-videos" className="scroll-mt-5 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-lg font-semibold">Não organizados</h3>
              <span className="text-xs text-muted-foreground">{filteredUnorganized.length} vídeos</span>
            </div>
            {loading ? null : filteredUnorganized.length === 0 ? (
              <p className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
                {unorganized.length ? "Nenhum vídeo corresponde à busca." : "Nenhum vídeo sem viagem associada."}
              </p>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2">
                {filteredUnorganized.map((video) => (
                  <VideoRow key={video.id} video={video} onClick={() => void openVideo(video)} />
                ))}
              </div>
            )}
          </section>
        </>
      )}
      {detailLoading && selectedVideo === null && selectedTrip && (
        <p className="sr-only" aria-live="polite">Carregando detalhes…</p>
      )}
    </div>
  )
}

function SummaryCard({ icon, label, value }: { icon: React.ReactNode; label: string; value: React.ReactNode }) {
  return (
    <Card>
      <CardContent className="flex items-center gap-3 p-4">
        <div className="grid size-10 place-items-center rounded-lg bg-primary/10 text-primary">{icon}</div>
        <div>
          <p className="text-xs text-muted-foreground">{label}</p>
          <p className="text-xl font-semibold">{value}</p>
        </div>
      </CardContent>
    </Card>
  )
}

function VideoRow({ video, onClick, context }: { video: LibraryVideo; onClick: () => void; context?: string }) {
  return (
    <button type="button" onClick={onClick} className="text-left">
      <Card className="transition-colors hover:border-primary/50">
        <CardContent className="flex min-w-0 items-center gap-3 p-4">
          <div className="grid size-10 shrink-0 place-items-center rounded-lg bg-muted">
            <Film className="size-5 text-muted-foreground" />
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium">{displayName(video)}</p>
            <p className="mt-1 text-xs text-muted-foreground">
              {formatDuration(video.duration)} · {video.width && video.height ? `${video.width}×${video.height}` : "Resolução desconhecida"}
            </p>
            {context && <p className="mt-1 truncate text-xs text-muted-foreground">{context}</p>}
          </div>
          <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
        </CardContent>
      </Card>
    </button>
  )
}
