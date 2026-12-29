import { SIDECAR_BASE } from "@/lib/api"

export interface LibraryMoment {
  id: string
  video_id: string
  category: string
  title: string | null
  description: string | null
  start_seconds: number
  end_seconds: number
  origin: "manual" | "analysis" | "import"
  status: "active" | "archived"
  created_at: string
  updated_at: string
}

export interface CreateLibraryMoment {
  category: string
  title?: string
  description?: string
  start_seconds: number
  end_seconds: number
}

async function checkedJson<T>(response: Response): Promise<T> {
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    const detail = typeof body.detail === "string" ? body.detail : `HTTP ${response.status}`
    throw new Error(detail)
  }
  return body as T
}

export async function getVideoMoments(videoId: string, includeArchived = false): Promise<LibraryMoment[]> {
  const query = includeArchived ? "?include_archived=true" : ""
  const response = await fetch(`${SIDECAR_BASE}/library/videos/${encodeURIComponent(videoId)}/moments${query}`)
  const body = await checkedJson<{ moments: LibraryMoment[] }>(response)
  return body.moments
}

export async function createVideoMoment(
  videoId: string,
  moment: CreateLibraryMoment,
): Promise<LibraryMoment> {
  const response = await fetch(
    `${SIDECAR_BASE}/library/videos/${encodeURIComponent(videoId)}/moments`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(moment),
    },
  )
  const body = await checkedJson<{ moment: LibraryMoment }>(response)
  return body.moment
}

export async function updateVideoMoment(
  momentId: string,
  moment: CreateLibraryMoment,
): Promise<LibraryMoment> {
  const response = await fetch(
    `${SIDECAR_BASE}/library/moments/${encodeURIComponent(momentId)}`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(moment),
    },
  )
  const body = await checkedJson<{ moment: LibraryMoment }>(response)
  return body.moment
}

export async function setVideoMomentStatus(
  momentId: string,
  action: "archive" | "restore",
): Promise<LibraryMoment> {
  const response = await fetch(
    `${SIDECAR_BASE}/library/moments/${encodeURIComponent(momentId)}/${action}`,
    { method: "POST" },
  )
  const body = await checkedJson<{ moment: LibraryMoment }>(response)
  return body.moment
}
