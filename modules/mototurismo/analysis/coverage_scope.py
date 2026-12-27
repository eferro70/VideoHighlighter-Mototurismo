"""Build verified TemporalScope v2 values from consolidated evidence."""

from __future__ import annotations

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


def build_temporal_scope(
    coverage_result: CoverageResult,
    *,
    source_duration_seconds: float,
    requested: TemporalInterval,
    stream_metadata: Mapping[str, Mapping[str, Any]],
) -> TemporalScope | None:
    """Build a v2 scope only when every represented stream has explicit metadata.

    Audio-only evidence is intentionally insufficient: TemporalScope requires
    verified video coverage to establish the source presentation timebase.
    """
    if not isinstance(coverage_result, CoverageResult):
        raise TypeError("coverage_result must be a CoverageResult")
    if not isinstance(requested, TemporalInterval):
        raise TypeError("requested must be a TemporalInterval")
    if coverage_result.requested is not None and coverage_result.requested != requested:
        raise ValueError("requested interval must match the coverage result")
    if isinstance(source_duration_seconds, bool) or not isinstance(
        source_duration_seconds, (int, float)
    ):
        raise TypeError("source_duration_seconds must be a number")
    duration = float(source_duration_seconds)
    if duration <= 0:
        raise ValueError("source_duration_seconds must be positive")
    if requested.start_seconds < 0 or requested.end_seconds > duration:
        raise ValueError("requested interval must be within the source duration")

    by_stream: dict[str, list[TemporalInterval]] = {}
    for (stream, _producer, _evidence_type), intervals in (
        coverage_result.coverage_by_source.items()
    ):
        by_stream.setdefault(stream, []).extend(intervals)

    if "video" not in by_stream:
        return None
    if not isinstance(stream_metadata, Mapping):
        raise TypeError("stream_metadata must be a mapping")
    if set(stream_metadata) != set(by_stream):
        raise ValueError("stream_metadata must describe every evidenced stream")

    stream_scopes = {}
    for stream, intervals_for_stream in by_stream.items():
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
            raise ValueError(f"unsupported {stream} metadata fields: {sorted(extra)}")
        if raw_metadata.get("measured") is not True:
            return None

        clipped = []
        for interval in by_stream[stream]:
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
