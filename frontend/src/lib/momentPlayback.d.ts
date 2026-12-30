export type PlaybackMode = "review" | "full"

export type PlaybackRange = {
  start: number
  end: number
}

export interface MomentPlaybackController {
  setMode(mode: PlaybackMode): void
  setRange(range: PlaybackRange | null, seekToStart?: boolean): void
  seek(seconds: number): void
  play(): Promise<void>
  repeat(): Promise<void> | undefined
  destroy(): void
}

export function isValidPlaybackRange(
  range: PlaybackRange | null,
): range is PlaybackRange

export function playbackRangeFromInputs(
  start: string,
  end: string,
): PlaybackRange | null

export function createMomentPlaybackController(
  video: HTMLVideoElement,
  onDuration?: (duration: number) => void,
): MomentPlaybackController
