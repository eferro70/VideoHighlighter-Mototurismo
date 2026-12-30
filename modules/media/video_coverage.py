"""Timestamp-based evidence that a video stream was actually decoded.

The producer deliberately performs a sequential PyAV decode rather than
inferring coverage from frame counts, FPS, sparse detector samples, or cache
presence. It emits bounded intervals only after the decoder has advanced past
the interval. If decoding fails or is cancelled, previously completed chunks
remain valid and the unfinished chunk is not emitted.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

from modules.media.coverage_evidence import CoverageEvidence


class VideoCoverageDecodeError(RuntimeError):
    """The video could not be decoded with trustworthy presentation timestamps."""


@dataclass(frozen=True)
class VideoCoverageSummary:
    frame_count: int
    evidence_count: int
    first_pts_seconds: float
    last_pts_seconds: float
    duration_seconds: float
    time_base_seconds: float
    cancelled: bool = False


class _ChunkEmitter:
    def __init__(
        self,
        callback: Callable[[CoverageEvidence], None] | None,
        chunk_seconds: float,
    ) -> None:
        self.callback = callback
        self.chunk_seconds = chunk_seconds
        self.bucket: int | None = None
        self.intervals: list[list[float]] = []
        self.evidence_count = 0

    def _flush(self) -> None:
        if self.bucket is None:
            return
        if self.callback is not None:
            for part, (start, end) in enumerate(self.intervals):
                if end <= start:
                    continue
                evidence = CoverageEvidence(
                    stream="video",
                    start_seconds=start,
                    end_seconds=end,
                    producer="video_decoder",
                    evidence_type="decoded_chunk",
                    evidence_id=f"chunk-{self.bucket:06d}-part-{part:03d}",
                )
                self.callback(evidence)
                self.evidence_count += 1
        self.bucket = None
        self.intervals = []

    def add(self, start: float, end: float) -> None:
        if end <= start:
            return
        cursor = start
        while cursor < end:
            bucket = int(math.floor(cursor / self.chunk_seconds))
            boundary = (bucket + 1) * self.chunk_seconds
            if self.bucket is not None and bucket != self.bucket:
                self._flush()
            if self.bucket is None:
                self.bucket = bucket

            part_end = min(end, boundary)
            if self.intervals and cursor <= self.intervals[-1][1] + 1e-9:
                self.intervals[-1][1] = max(self.intervals[-1][1], part_end)
            else:
                self.intervals.append([cursor, part_end])

            cursor = part_end
            if cursor >= boundary - 1e-9:
                self._flush()

    def finish(self, *, complete: bool) -> None:
        if complete:
            self._flush()
        else:
            # Do not turn a partial, unfinished bucket into evidence.
            self.bucket = None
            self.intervals = []


def _frame_time(frame, stream_time_base: float) -> tuple[float, float]:
    pts = getattr(frame, "pts", None)
    if isinstance(pts, bool) or not isinstance(pts, int):
        raise VideoCoverageDecodeError(
            "decoded frame has no integer presentation timestamp"
        )

    time_base = getattr(frame, "time_base", None) or stream_time_base
    try:
        scale = float(time_base)
    except (TypeError, ValueError, ZeroDivisionError) as exc:
        raise VideoCoverageDecodeError("video frame has an invalid time base") from exc
    if not math.isfinite(scale) or scale <= 0:
        raise VideoCoverageDecodeError("video frame has an invalid time base")

    timestamp = pts * scale
    if not math.isfinite(timestamp):
        raise VideoCoverageDecodeError("video frame timestamp is not finite")

    raw_duration = getattr(frame, "duration", None)
    duration = 0.0
    if (
        isinstance(raw_duration, int)
        and not isinstance(raw_duration, bool)
        and raw_duration > 0
    ):
        duration = raw_duration * scale
        if not math.isfinite(duration) or duration <= 0:
            duration = 0.0
    return timestamp, duration


def decode_video_coverage(
    video_path: str,
    *,
    on_chunk_completed: Callable[[CoverageEvidence], None] | None = None,
    cancel_flag=None,
    chunk_seconds: float = 10.0,
) -> VideoCoverageSummary:
    """Decode the first video stream and emit completed PTS-based intervals.

    Times are relative to the first successfully decoded video PTS, matching
    the TemporalScope first-valid-video-PTS clock origin. The last frame is
    included only when it carries an explicit positive duration; otherwise the
    final interval ends at the last subsequent PTS observed.
    """
    if not isinstance(video_path, str) or not video_path.strip():
        raise ValueError("video_path must be a non-empty string")
    if isinstance(chunk_seconds, bool) or not isinstance(chunk_seconds, (int, float)):
        raise TypeError("chunk_seconds must be a number")
    chunk_seconds = float(chunk_seconds)
    if not math.isfinite(chunk_seconds) or chunk_seconds <= 0:
        raise ValueError("chunk_seconds must be positive and finite")

    try:
        import av
    except ImportError as exc:
        raise VideoCoverageDecodeError("PyAV is not installed") from exc

    try:
        container = av.open(video_path, mode="r")
    except Exception as exc:
        raise VideoCoverageDecodeError(f"could not open video: {exc}") from exc

    emitter = _ChunkEmitter(on_chunk_completed, chunk_seconds)
    frame_count = 0
    origin = None
    previous_time = None
    previous_duration = 0.0
    last_time = 0.0
    time_base_seconds = 0.0
    cancelled = False
    complete = False

    try:
        streams = getattr(container, "streams", None)
        video_streams = getattr(streams, "video", None) if streams is not None else None
        if not video_streams:
            raise VideoCoverageDecodeError("source has no video stream")
        stream = video_streams[0]
        try:
            stream_time_base = float(stream.time_base)
        except (TypeError, ValueError, ZeroDivisionError, AttributeError) as exc:
            raise VideoCoverageDecodeError("video stream has no valid time base") from exc
        if not math.isfinite(stream_time_base) or stream_time_base <= 0:
            raise VideoCoverageDecodeError("video stream has no valid time base")

        try:
            frames = iter(container.decode(stream))
        except Exception as exc:
            raise VideoCoverageDecodeError(f"could not start video decode: {exc}") from exc

        while True:
            if cancel_flag is not None and cancel_flag.is_set():
                cancelled = True
                break
            try:
                frame = next(frames)
            except StopIteration:
                complete = True
                break
            except Exception as exc:
                raise VideoCoverageDecodeError(
                    f"decoder failed after {frame_count} frame(s): {exc}"
                ) from exc

            timestamp, duration = _frame_time(frame, stream_time_base)
            if origin is None:
                origin = timestamp
                time_base_seconds = float(
                    getattr(frame, "time_base", None) or stream_time_base
                )
            relative_time = timestamp - origin

            if previous_time is not None:
                if relative_time <= previous_time:
                    raise VideoCoverageDecodeError(
                        "video presentation timestamps are not strictly increasing"
                    )
                # Prefer the decoded frame's explicit display duration. When
                # absent, the next PTS is the only measured end boundary.
                interval_end = (
                    previous_time + previous_duration
                    if previous_duration > 0
                    else relative_time
                )
                interval_end = min(interval_end, relative_time)
                if interval_end > previous_time:
                    emitter.add(previous_time, interval_end)

            previous_time = relative_time
            previous_duration = duration
            last_time = relative_time
            frame_count += 1

        if frame_count == 0:
            raise VideoCoverageDecodeError("video decoder produced no frames")

        if complete and not cancelled and previous_time is not None:
            if previous_duration > 0:
                emitter.add(previous_time, previous_time + previous_duration)
            emitter.finish(complete=True)
        else:
            emitter.finish(complete=False)

        duration_seconds = last_time
        if complete and previous_duration > 0:
            duration_seconds = last_time + previous_duration

        return VideoCoverageSummary(
            frame_count=frame_count,
            evidence_count=emitter.evidence_count,
            first_pts_seconds=float(origin),
            last_pts_seconds=float(origin + last_time),
            duration_seconds=max(0.0, duration_seconds),
            time_base_seconds=time_base_seconds,
            cancelled=cancelled,
        )
    finally:
        try:
            container.close()
        except Exception:
            pass
