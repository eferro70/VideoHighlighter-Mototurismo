const HAVE_METADATA = 1

export function isValidPlaybackRange(range) {
  return range !== null
    && Number.isFinite(range.start)
    && Number.isFinite(range.end)
    && range.start >= 0
    && range.end > range.start
}

export function playbackRangeFromInputs(start, end) {
  if (!start.trim() || !end.trim()) return null
  const range = { start: Number(start), end: Number(end) }
  return isValidPlaybackRange(range) ? range : null
}

export function createMomentPlaybackController(video, onDuration) {
  let mode = "full"
  let range = null
  let pendingSeek = null
  let resumeAfterSeek = false

  const position = (seconds) => {
    if (video.readyState < HAVE_METADATA) {
      pendingSeek = seconds
      return
    }
    pendingSeek = null
    video.currentTime = seconds
  }

  const onLoadedMetadata = () => {
    if (onDuration) onDuration(video.duration)
    if (pendingSeek !== null) {
      const target = pendingSeek
      pendingSeek = null
      video.currentTime = target
    } else if (mode === "review" && range) {
      video.currentTime = range.start
    }
  }

  const onPlay = () => {
    if (
      mode !== "review"
      || !range
      || (video.currentTime >= range.start && video.currentTime < range.end)
    ) return

    video.pause()
    resumeAfterSeek = true
    position(range.start)
  }

  const onSeeked = () => {
    if (!resumeAfterSeek) return
    resumeAfterSeek = false
    if (mode === "review" && range && video.currentTime < range.end) {
      void video.play().catch(() => undefined)
    }
  }

  const onSeeking = () => {
    if (mode !== "review" || !range) return
    if (video.currentTime < range.start || video.currentTime > range.end) {
      video.currentTime = Math.min(
        range.end,
        Math.max(range.start, video.currentTime),
      )
    }
  }

  const onTimeUpdate = () => {
    if (mode !== "review" || !range || video.currentTime < range.end) return
    video.pause()
    if (video.currentTime > range.end) video.currentTime = range.end
  }

  const listeners = [
    ["loadedmetadata", onLoadedMetadata],
    ["play", onPlay],
    ["seeked", onSeeked],
    ["seeking", onSeeking],
    ["timeupdate", onTimeUpdate],
  ]
  for (const [event, listener] of listeners) {
    video.addEventListener(event, listener)
  }

  return {
    setMode(nextMode) {
      mode = nextMode
      if (mode === "full") {
        pendingSeek = null
        resumeAfterSeek = false
      }
    },
    setRange(nextRange, seekToStart = false) {
      resumeAfterSeek = false
      range = isValidPlaybackRange(nextRange) ? { ...nextRange } : null
      if (seekToStart && range) position(range.start)
    },
    seek(seconds) {
      const target = mode === "review" && range
        ? Math.min(range.end, Math.max(range.start, seconds))
        : Math.max(0, seconds)
      position(target)
    },
    play() {
      return video.play()
    },
    repeat() {
      if (!range) return
      mode = "review"
      resumeAfterSeek = false
      position(range.start)
      return video.play()
    },
    destroy() {
      for (const [event, listener] of listeners) {
        video.removeEventListener(event, listener)
      }
      mode = "full"
      range = null
      pendingSeek = null
      resumeAfterSeek = false
    },
  }
}
