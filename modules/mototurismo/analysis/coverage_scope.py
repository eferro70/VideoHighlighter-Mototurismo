"""Build verified TemporalScope v2 values from selected coverage evidence."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from modules.media.coverage_evidence import CoverageResult
from modules.mototurismo.library.temporal_scope import (
    TemporalInterval,
    TemporalScope,
    TemporalStreamScope,
    normalise_intervals,
)


def _intersect(
    left: list[tuple[float, float]],
    right: tuple[TemporalInterval, ...],
) -> list[tuple[float, float]]:
    result = []
    i = j = 0
    while i < len(left) and j < len(right):
        start = max(left[i][0], right[j].start_seconds)
        end = min(left[i][1], right[j].end_seconds)
        if start < end:
            result.append((start, end))
        if left[i][1] <= right[j].end_seconds:
            i += 1
        else:
            j += 1
    return result


def _select_sources(
    coverage_result: CoverageResult,
    source_selection: Mapping[str, tuple[str, str]] | None,
) -> dict[str, tuple[TemporalInterval, ...]] | None:
    """Select stream-level evidence; keep detector evidence task-specific."""
    available: dict[str, dict[tuple[str, str], tuple[TemporalInterval, ...]]] = {}
    for (stream, producer, evidence_type), intervals in (
        coverage_result.coverage_by_source.items()
    ):
        available.setdefault(stream, {})[(producer, evidence_type)] = intervals

    # TemporalScope describes stream-level temporal availability, not the
    # temporal footprint of individual semantic detectors. Only the sequential
    # decoder establishes video-stream coverage; detector evidence remains in
    # CoverageResult, independently grouped by producer and evidence type.
    video_source = ("video_decoder", "decoded_chunk")
    video_sources = available.get("video", {})

    if source_selection is None:
        if video_source not in video_sources:
            return None

        selected = {"video": video_sources[video_source]}
        # Transcript/classifier evidence proves task execution, not generic
        # audio-stream decoding. Reserve audio scope for a future sequential
        # audio decoder producer with its own measured decode evidence.
        audio_source = ("audio_decoder", "decoded_chunk")
        audio_sources = available.get("audio", {})
        if audio_source in audio_sources:
            selected["audio"] = audio_sources[audio_source]
        return selected

    if not isinstance(source_selection, Mapping):
        raise TypeError("source_selection must be a mapping")
    if "video" not in source_selection:
        raise ValueError("source_selection must select video evidence")

    selected = {}
    for stream, source in source_selection.items():
        if stream not in {"audio", "video"}:
            raise ValueError(f"unsupported stream in source_selection: {stream}")
        if (
            not isinstance(source, tuple)
            or len(source) != 2
            or any(not isinstance(value, str) or not value.strip() for value in source)
        ):
            raise ValueError(
                "source_selection values must be (producer, evidence_type) tuples"
            )
        expected_source = (
            video_source if stream == "video"
            else ("audio_decoder", "decoded_chunk")
        )
        if source != expected_source:
            raise ValueError(
                f"TemporalScope {stream} coverage must use {expected_source!r}; "
                "task-specific evidence remains in CoverageResult"
            )
        stream_sources = available.get(stream)
        if stream_sources is None or source not in stream_sources:
            raise ValueError(
                f"selected source {source!r} has no {stream} coverage evidence"
            )
        selected[stream] = stream_sources[source]
    return selected


def build_temporal_scope(
    coverage_result: CoverageResult,
    *,
    source_duration_seconds: float,
    requested: TemporalInterval,
    stream_metadata: Mapping[str, Mapping[str, Any]],
    source_selection: Mapping[str, tuple[str, str]] | None = None,
) -> TemporalScope | None:
    """Build a v2 scope only from one explicitly selected source per stream.

    Video scope is based exclusively on sequential decoder evidence. Motion,
    object, action, and transcript evidence describes task-specific analysis
    and is retained in CoverageResult, but cannot establish generic stream
    availability. Audio scope is included only when a dedicated sequential
    audio decoder has emitted measured decoded_chunk evidence.

    Audio-only evidence is intentionally insufficient: TemporalScope requires
    verified video coverage to establish the source presentation timebase.
    """
    if not isinstance(coverage_result, CoverageResult):
        raise TypeError("coverage_result must be a CoverageResult")
    if not isinstance(requested, TemporalInterval):
        raise TypeError("requested must be a TemporalInterval")
    if (
        coverage_result.requested is not None
        and coverage_result.requested != requested
    ):
        raise ValueError("requested interval must match the coverage result")
    if isinstance(source_duration_seconds, bool) or not isinstance(
        source_duration_seconds, (int, float)
    ):
        raise TypeError("source_duration_seconds must be a number")
    duration = float(source_duration_seconds)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("source_duration_seconds must be finite and positive")
    if requested.start_seconds < 0 or requested.end_seconds > duration:
        raise ValueError("requested interval must be within the source duration")

    by_stream = _select_sources(coverage_result, source_selection)
    if by_stream is None or "video" not in by_stream:
        return None

    if not isinstance(stream_metadata, Mapping):
        raise TypeError("stream_metadata must be a mapping")
    if not set(by_stream).issubset(stream_metadata):
        raise ValueError("stream_metadata must describe every selected stream")

    stream_scopes = {}
    for stream, source_intervals in by_stream.items():
        raw_metadata = stream_metadata[stream]
        if not isinstance(raw_metadata, Mapping):
            raise TypeError(f"{stream} metadata must be a mapping")
        allowed = {
            "method",
            "measured",
            "frame_rate_mode",
            "boundary_resolution_seconds",
            "first_pts_seconds",
            "last_pts_seconds",
            "sample_rate_hz",
            "limitations",
        }
        extra = set(raw_metadata) - allowed
        if extra:
            raise ValueError(
                f"unsupported {stream} metadata fields: {sorted(extra)}"
            )
        if raw_metadata.get("measured") is not True:
            return None

        clipped = []
        for interval in source_intervals:
            start = max(interval.start_seconds, requested.start_seconds)
            end = min(interval.end_seconds, requested.end_seconds)
            if start < end:
                clipped.append(TemporalInterval(start, end))
        intervals = normalise_intervals(tuple(clipped))
        if not intervals:
            return None

        stream_scopes[stream] = TemporalStreamScope(
            coverage_intervals=intervals,
            method=raw_metadata.get("method", ""),
            measured=True,
            frame_rate_mode=raw_metadata.get("frame_rate_mode"),
            boundary_resolution_seconds=raw_metadata.get(
                "boundary_resolution_seconds"
            ),
            first_pts_seconds=raw_metadata.get("first_pts_seconds"),
            last_pts_seconds=raw_metadata.get("last_pts_seconds"),
            sample_rate_hz=raw_metadata.get("sample_rate_hz"),
            limitations=tuple(raw_metadata.get("limitations", ())),
        )

    common = [(requested.start_seconds, requested.end_seconds)]
    for stream in stream_scopes.values():
        common = _intersect(common, stream.coverage_intervals)
        if not common:
            return None
    processed_duration = sum(end - start for start, end in common)
    if processed_duration <= 0:
        return None

    full_request = (
        requested.start_seconds == 0.0
        and requested.end_seconds == duration
    )
    full_coverage = full_request and all(
        stream.coverage_intervals[0].start_seconds <= 0.0
        and stream.coverage_intervals[-1].end_seconds >= duration
        and all(
            left.end_seconds >= right.start_seconds
            for left, right in zip(
                stream.coverage_intervals, stream.coverage_intervals[1:]
            )
        )
        for stream in stream_scopes.values()
    )

    return TemporalScope(
        schema_version=2,
        scope_kind="full" if full_coverage else "partial",
        timebase="source_presentation_seconds",
        clock_origin="first_valid_video_pts",
        source_duration_seconds=duration,
        requested=requested,
        processed_duration_seconds=processed_duration,
        streams=stream_scopes,
    )
