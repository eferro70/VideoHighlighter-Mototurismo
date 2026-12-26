"""Presentation timestamps and streaming video-frame access for the Library.

Decoded PTS values are retained in the container presentation clock. Source
seconds are measured from the first decoded video frame with a valid PTS.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Literal


FramePTSStatus = Literal[
    "valid",
    "missing_pts",
    "missing_timebase",
    "invalid_timebase",
    "duplicate",
    "regressive",
]
FrameRateMode = Literal["cfr", "unknown"]
_MAX_VFR_PATTERN_PERIOD = 16


def _fraction(value: Any) -> Fraction | None:
    if value is None:
        return None
    try:
        result = Fraction(value)
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None
    return result.limit_denominator(1_000_000) if isinstance(value, float) else result


def _seconds(value: Fraction | None) -> float | None:
    return float(value) if value is not None else None


def _fraction_text(value: Fraction | None) -> str | None:
    return f"{value.numerator}/{value.denominator}" if value is not None else None


def _timebase_seconds(value: Fraction | None) -> float | None:
    if value is None or value <= 0:
        return None
    return float(value)


@dataclass(frozen=True)
class DecodedVideoFrame:
    """One frame in decoder order, retaining raw PTS and both time domains."""

    index: int
    frame_bgr: Any
    pts: int | None
    time_base: str | None
    container_presentation_seconds: float | None
    source_seconds: float | None
    offset_seconds: float | None
    pts_status: FramePTSStatus


class PresentationTimeline:
    """Stream frames and collect a bounded profile of presentation timestamps.

    ``video_stream`` is a zero-based ordinal among video streams, not the
    container's stream index. The source clock is anchored at the first
    decoded video frame with both a PTS and a valid timebase.

    Variable frame rate cannot be confirmed from PTS spacing alone because a
    repeated delta pattern can also result from systematic frame loss. Such
    patterns are reported as unconfirmed candidates and the mode remains
    ``unknown`` unless all observed deltas are equal (CFR).
    """

    def __init__(self, path: str, *, video_stream: int = 0):
        import av

        if isinstance(video_stream, bool) or not isinstance(video_stream, int):
            raise TypeError("video_stream must be a non-negative integer")
        if video_stream < 0:
            raise ValueError("video_stream must be a non-negative video ordinal")

        self._av = av
        self.path = str(path)
        self.container = av.open(self.path)
        self._closed = False

        try:
            self.video = self._select_video_stream(video_stream)
            self.audio = next(
                (stream for stream in self.container.streams
                 if stream.type == "audio"),
                None,
            )
            self._video_ordinal = video_stream
            self._video_static = self._capture_stream_metadata(self.video)
            self._audio_static = (
                self._capture_stream_metadata(self.audio)
                if self.audio is not None else None
            )
            self._format_start_seconds = (
                Fraction(int(self.container.start_time), int(av.time_base))
                if self.container.start_time is not None and av.time_base
                else None
            )
            self._format_duration_seconds = (
                Fraction(int(self.container.duration), int(av.time_base))
                if self.container.duration is not None and av.time_base
                else None
            )

            selected_streams = [self.video]
            if self.audio is not None:
                selected_streams.append(self.audio)
            self._decoder = iter(self.container.decode(*selected_streams))
        except BaseException:
            self.close()
            raise
        self._inspection_complete = False
        self._video_index = 0
        self._last_interpretable_video_time: Fraction | None = None
        self._previous_video_frame_had_time = False
        self._visual_anchor: Fraction | None = None
        self._visual_anchor_pts: int | None = None
        self._visual_anchor_time_base: Fraction | None = None
        self._first_video_pts: int | None = None
        self._first_video_time_base: Fraction | None = None
        self._video_pts_counts = {
            "valid": 0,
            "missing_pts": 0,
            "missing_timebase": 0,
            "invalid_timebase": 0,
            "duplicate": 0,
            "regressive": 0,
        }
        self._video_delta_count = 0
        self._video_delta_min: Fraction | None = None
        self._video_delta_max: Fraction | None = None
        self._video_delta_sum = Fraction(0)
        self._vfr_patterns = [
            {"pattern": [], "consistent": True}
            for _ in range(_MAX_VFR_PATTERN_PERIOD)
        ]
        self._video_frame_timebase_resolution: Fraction | None = None
        self._audio_first_seen = False
        self._audio_first_pts: int | None = None
        self._audio_first_time_base: Fraction | None = None
        self._audio_first_time: Fraction | None = None
        self._audio_first_status: FramePTSStatus | None = None

    def _capture_stream_metadata(self, stream) -> dict:
        time_base = _fraction(stream.time_base)
        start_pts = stream.start_time
        duration_ts = getattr(stream, "duration", None)
        return {
            "index": int(stream.index),
            "start_pts": int(start_pts) if start_pts is not None else None,
            "time_base": time_base,
            "start_seconds": (
                Fraction(int(start_pts)) * time_base
                if start_pts is not None and time_base is not None
                and time_base > 0
                else None
            ),
            "duration_ts": (
                int(duration_ts) if duration_ts is not None else None
            ),
            "nominal_frame_rate": _fraction(
                getattr(stream, "average_rate", None)
                or getattr(stream, "base_rate", None)
            ),
        }

    def _select_video_stream(self, ordinal: int):
        streams = [stream for stream in self.container.streams
                   if stream.type == "video"]
        if ordinal < 0:
            self.container.close()
            self._closed = True
            raise ValueError("video_stream must be a non-negative video ordinal")
        try:
            return streams[ordinal]
        except IndexError as exc:
            self.container.close()
            self._closed = True
            raise ValueError(
                f"Video stream ordinal {ordinal} does not exist in {self.path}"
            ) from exc

    def __enter__(self) -> "PresentationTimeline":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def __iter__(self) -> "PresentationTimeline":
        return self

    def __next__(self) -> DecodedVideoFrame:
        if self._closed:
            raise StopIteration

        try:
            while True:
                frame = next(self._decoder)
                if isinstance(frame, self._av.AudioFrame):
                    self._record_first_audio_frame(frame)
                    continue
                if isinstance(frame, self._av.VideoFrame):
                    return self._record_video_frame(frame)
        except StopIteration:
            self._inspection_complete = True
            self.close()
            raise
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _frame_timing(
        frame, stream_static: dict
    ) -> tuple[int | None, Fraction | None, Fraction | None, FramePTSStatus]:
        pts = frame.pts
        raw_pts = int(pts) if pts is not None else None
        frame_time_base = getattr(frame, "time_base", None)
        if frame_time_base is None:
            time_base = stream_static["time_base"]
            if time_base is None:
                return raw_pts, None, None, "missing_timebase"
            if time_base <= 0:
                return raw_pts, time_base, None, "invalid_timebase"
        else:
            time_base = _fraction(frame_time_base)
            if time_base is None or time_base <= 0:
                return raw_pts, time_base, None, "invalid_timebase"

        if raw_pts is None:
            return None, time_base, None, "missing_pts"
        return (
            raw_pts,
            time_base,
            Fraction(raw_pts) * time_base,
            "valid",
        )

    def _record_first_audio_frame(self, frame) -> None:
        if self._audio_first_seen:
            return
        self._audio_first_seen = True
        (
            self._audio_first_pts,
            self._audio_first_time_base,
            self._audio_first_time,
            self._audio_first_status,
        ) = self._frame_timing(frame, self._audio_static)

    def _record_video_frame(self, frame) -> DecodedVideoFrame:
        pts, time_base, presentation_time, status = self._frame_timing(
            frame, self._video_static
        )
        if time_base is not None and time_base > 0:
            self._video_frame_timebase_resolution = max(
                self._video_frame_timebase_resolution or time_base,
                time_base,
            )

        prior_time = self._last_interpretable_video_time
        if status == "valid":
            if prior_time is not None:
                if presentation_time == prior_time:
                    status = "duplicate"
                elif presentation_time < prior_time:
                    status = "regressive"
            if status == "valid":
                self._video_pts_counts["valid"] += 1
                if self._visual_anchor is None:
                    self._visual_anchor = presentation_time
                    self._visual_anchor_pts = pts
                    self._visual_anchor_time_base = time_base
            else:
                self._video_pts_counts[status] += 1
            if (
                status == "valid"
                and self._previous_video_frame_had_time
                and prior_time is not None
            ):
                delta = presentation_time - prior_time
                if delta > 0:
                    self._record_video_delta(delta)
                    self._video_delta_sum += delta
            if status == "valid":
                self._last_interpretable_video_time = presentation_time
                self._previous_video_frame_had_time = True
            else:
                # Do not calculate a delta across duplicate or regressive PTS.
                self._previous_video_frame_had_time = False
        else:
            self._video_pts_counts[status] += 1
            self._previous_video_frame_had_time = False

        if self._video_index == 0:
            self._first_video_pts = pts
            self._first_video_time_base = time_base

        source_time = (
            presentation_time - self._visual_anchor
            if presentation_time is not None and self._visual_anchor is not None
            else None
        )
        result = DecodedVideoFrame(
            index=self._video_index,
            frame_bgr=frame.to_ndarray(format="bgr24"),
            pts=pts,
            time_base=_fraction_text(time_base),
            container_presentation_seconds=_seconds(presentation_time),
            source_seconds=_seconds(source_time),
            offset_seconds=_seconds(source_time),
            pts_status=status,
        )
        self._video_index += 1
        return result

    def _record_video_delta(self, delta: Fraction) -> None:
        delta_index = self._video_delta_count
        self._video_delta_count += 1
        self._video_delta_min = (
            delta if self._video_delta_min is None
            else min(self._video_delta_min, delta)
        )
        self._video_delta_max = (
            delta if self._video_delta_max is None
            else max(self._video_delta_max, delta)
        )
        for period, candidate in enumerate(self._vfr_patterns, start=1):
            pattern = candidate["pattern"]
            if delta_index < period:
                pattern.append(delta)
            elif candidate["consistent"]:
                if delta != pattern[delta_index % period]:
                    candidate["consistent"] = False

    def _vfr_pattern_candidates(self) -> list[dict]:
        """Return repeated non-constant delta patterns without confirming VFR."""
        candidates = []
        for period, candidate in enumerate(self._vfr_patterns, start=1):
            pattern = candidate["pattern"]
            if (
                period >= 2
                and candidate["consistent"]
                and self._video_delta_count >= period * 3
                and len(set(pattern)) > 1
            ):
                candidates.append({
                    "period_intervals": period,
                    "repetitions_observed": self._video_delta_count // period,
                    "pattern_seconds": [_seconds(delta) for delta in pattern],
                    "status": "unconfirmed",
                })
        return candidates

    def close(self) -> None:
        """Close the decoder/container; early close leaves inspection incomplete."""
        if not self._closed:
            self._closed = True
            self.container.close()

    @property
    def metadata(self) -> dict:
        """Return metadata from captured stream properties and observations."""
        video_static = self._video_static
        video_tb = video_static["time_base"]
        video_start_time = video_static["start_seconds"]
        anchor = self._visual_anchor

        if not self._inspection_complete:
            frame_rate_mode: FrameRateMode = "unknown"
        elif (
            self._video_index < 2
            or any(self._video_pts_counts[key] for key in (
                "missing_pts",
                "missing_timebase",
                "invalid_timebase",
                "duplicate",
                "regressive",
            ))
            or self._video_delta_count != self._video_index - 1
        ):
            frame_rate_mode = "unknown"
        elif self._video_delta_min == self._video_delta_max:
            frame_rate_mode = "cfr"
        else:
            frame_rate_mode = "unknown"

        return {
            "clock": {
                "name": "source_seconds",
                "origin": "first_valid_video_pts",
                "visual_anchor_container_presentation_seconds": _seconds(anchor),
                "visual_anchor_source_seconds": (
                    0.0 if anchor is not None else None
                ),
                "visual_anchor_pts": self._visual_anchor_pts,
                "visual_anchor_time_base": _fraction_text(
                    self._visual_anchor_time_base
                ),
                "first_decoded_video_frame_pts": self._first_video_pts,
                "first_decoded_video_frame_time_base": _fraction_text(
                    self._first_video_time_base
                ),
                "format_start_container_presentation_seconds": _seconds(
                    self._format_start_seconds
                ),
            },
            "format": {
                "start_time_seconds": _seconds(self._format_start_seconds),
                "duration_seconds": _seconds(self._format_duration_seconds),
            },
            "video": {
                "stream_ordinal": self._video_ordinal,
                "stream_index": video_static["index"],
                "stream_start_pts": video_static["start_pts"],
                "stream_start_container_presentation_seconds": _seconds(
                    video_start_time
                ),
                "stream_start_source_seconds": (
                    _seconds(video_start_time - anchor)
                    if video_start_time is not None and anchor is not None
                    else None
                ),
                "stream_start_offset_seconds": (
                    _seconds(video_start_time - anchor)
                    if video_start_time is not None and anchor is not None
                    else None
                ),
                "time_base": _fraction_text(video_tb),
                "timebase_resolution_seconds": _timebase_seconds(video_tb),
                "observed_frame_timebase_resolution_seconds": _timebase_seconds(
                    self._video_frame_timebase_resolution
                ),
                "nominal_frame_rate": _fraction_text(
                    video_static["nominal_frame_rate"]
                ),
                "frame_rate_mode": frame_rate_mode,
                "frame_rate_mode_limitation": (
                    "non-uniform PTS deltas cannot distinguish VFR from "
                    "systematic frame loss or discontinuities"
                ),
                "vfr_pattern_candidates": self._vfr_pattern_candidates(),
                "frame_count_observed": self._video_index,
                "inspection_complete": self._inspection_complete,
                "pts_status_counts": dict(self._video_pts_counts),
                "observed_frame_interval_seconds": {
                    "count": self._video_delta_count,
                    "minimum": _seconds(self._video_delta_min),
                    "maximum": _seconds(self._video_delta_max),
                    "mean": (
                        float(self._video_delta_sum / self._video_delta_count)
                        if self._video_delta_count else None
                    ),
                },
                "effective_boundary_precision_seconds": None,
                "effective_boundary_precision_status": "not_established",
            },
            "audio": self._audio_metadata(anchor),
            "precision": {
                "video_timebase_resolution_seconds": _timebase_seconds(video_tb),
                "video_observed_frame_timebase_resolution_seconds": (
                    _timebase_seconds(self._video_frame_timebase_resolution)
                ),
                "video_observed_interval_seconds": {
                    "minimum": _seconds(self._video_delta_min),
                    "maximum": _seconds(self._video_delta_max),
                },
                "video_effective_boundary_precision_seconds": None,
                "video_effective_boundary_precision_status": "not_established",
                "inspection_complete": self._inspection_complete,
                "limitations": [
                    "timebase resolution is not proof of effective boundary accuracy",
                    "audio codec priming and audible sample start are not interpreted",
                    "unexplained frame-timestamp discontinuities are not classified as VFR",
                ],
            },
        }

    def _audio_metadata(self, anchor: Fraction | None) -> dict:
        static = self._audio_static
        if static is None:
            return {"present": False}

        stream_start = static["start_seconds"]
        first_source = (
            self._audio_first_time - anchor
            if self._audio_first_time is not None and anchor is not None
            else None
        )
        stream_source = (
            stream_start - anchor
            if stream_start is not None and anchor is not None
            else None
        )
        return {
            "present": True,
            "stream_index": static["index"],
            "stream_start_pts": static["start_pts"],
            "stream_start_time_base": _fraction_text(static["time_base"]),
            "time_base": _fraction_text(static["time_base"]),
            "timebase_resolution_seconds": _timebase_seconds(
                static["time_base"]
            ),
            "stream_start_container_presentation_seconds": _seconds(stream_start),
            "stream_start_source_seconds": _seconds(stream_source),
            "stream_start_offset_seconds": _seconds(stream_source),
            "first_decoded_frame_pts": self._audio_first_pts,
            "first_decoded_frame_time_base": _fraction_text(
                self._audio_first_time_base
            ),
            "first_decoded_frame_container_presentation_seconds": _seconds(
                self._audio_first_time
            ),
            "first_decoded_frame_source_seconds": _seconds(first_source),
            "first_decoded_frame_offset_seconds": _seconds(first_source),
            "first_decoded_frame_status": (
                "not_inspected"
                if not self._audio_first_seen
                else self._audio_first_status
            ),
            "audible_start_source_seconds": None,
            "audible_start_offset_seconds": None,
        }
