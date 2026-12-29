"""Conservative proposals from a validated event timeline.

This module does not infer semantic events from object labels. Callers must
supply an explicit event-type-to-library-category mapping. Candidates with
fewer than two positive sightings, unknown categories, or observations outside
known video coverage are withheld for human/contextual handling.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Mapping, Sequence

from modules.media.event_timeline import EventCandidate, EventObservation
from modules.mototurismo.library.temporal_scope import TemporalScope


@dataclass(frozen=True)
class MomentProposal:
    event_type: str
    source: str
    observed_start_seconds: float
    observed_end_seconds: float
    title: str
    categories: tuple[tuple[str, str], ...]
    evidence: tuple[dict, ...]
    confidence_band: str = "intermediate"


@dataclass(frozen=True)
class GenerationResult:
    proposals: tuple[MomentProposal, ...]
    withheld: tuple[tuple[str, str, str], ...]


def _categories_for(
    event_type: str, category_map: Mapping[str, str | Sequence[str]]
) -> tuple[tuple[str, str], ...]:
    raw = category_map.get(event_type)
    if isinstance(raw, str):
        values = [raw]
    elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        values = list(raw)
    else:
        return ()
    clean = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("category mappings must contain non-empty strings")
        name = value.strip()
        if name not in clean:
            clean.append(name)
    if not clean:
        return ()
    return tuple((name, "primary" if index == 0 else "secondary")
                 for index, name in enumerate(clean))


def _covered(timestamp: float, scope: TemporalScope) -> bool:
    video = scope.streams["video"]
    return any(
        interval.start_seconds <= timestamp <= interval.end_seconds
        for interval in video.coverage_intervals
    )




def _contextual_evidence_for_interval(
    contextual_evidence, *, start, end, temporal_scope
):
    """Select context overlapping an existing proposal, never create one."""
    if isinstance(contextual_evidence, (str, bytes)) or not isinstance(
        contextual_evidence, Sequence
    ):
        raise ValueError("contextual_evidence must be a sequence")

    selected = []
    seen = set()
    coverage = temporal_scope.streams["video"].coverage_intervals
    for item in contextual_evidence:
        if not isinstance(item, Mapping):
            raise ValueError("contextual evidence items must be mappings")
        event_type = item.get("event_type")
        source = item.get("source")
        state = item.get("state")
        confidence = item.get("confidence")
        if (not isinstance(event_type, str) or not event_type.strip()
                or not isinstance(source, str) or not source.strip()):
            raise ValueError("contextual evidence requires event_type and source")
        if state != "unknown" or confidence is not None:
            raise ValueError("contextual evidence must be unknown with no confidence")

        interval_start = item.get(
            "context_start_seconds", item.get("scene_start_seconds")
        )
        interval_end = item.get(
            "context_end_seconds", item.get("scene_end_seconds")
        )
        core = {
            "event_type": event_type.strip(),
            "source": source.strip(),
            "state": "unknown",
            "confidence": None,
        }
        details = {
            key: value for key, value in item.items()
            if key not in {"event_type", "source", "timestamp_seconds", "state", "confidence"}
        }

        if interval_start is not None or interval_end is not None:
            if (isinstance(interval_start, bool) or isinstance(interval_end, bool)
                    or not isinstance(interval_start, (int, float))
                    or not isinstance(interval_end, (int, float))
                    or not math.isfinite(interval_start) or not math.isfinite(interval_end)
                    or interval_start < 0 or interval_end <= interval_start):
                raise ValueError("contextual interval is invalid")
            overlap_start = max(start, float(interval_start))
            overlap_end = min(end, float(interval_end))
            if overlap_end <= overlap_start:
                continue
            for interval in coverage:
                covered_start = max(overlap_start, interval.start_seconds)
                covered_end = min(overlap_end, interval.end_seconds)
                if covered_end <= covered_start:
                    continue
                timestamp = (covered_start + covered_end) / 2.0
                key = (core["event_type"], core["source"], timestamp)
                if key in seen:
                    continue
                seen.add(key)
                record = {
                    **core,
                    "timestamp_seconds": timestamp,
                    **details,
                    "overlap_start_seconds": covered_start,
                    "overlap_end_seconds": covered_end,
                }
                selected.append(record)
            continue

        timestamp = item.get("timestamp_seconds")
        if (isinstance(timestamp, bool) or not isinstance(timestamp, (int, float))
                or not math.isfinite(timestamp) or timestamp < start or timestamp > end):
            continue
        timestamp = float(timestamp)
        if not _covered(timestamp, temporal_scope):
            continue
        key = (core["event_type"], core["source"], timestamp)
        if key in seen:
            continue
        seen.add(key)
        selected.append({
            **core,
            "timestamp_seconds": timestamp,
            **details,
        })

    return tuple(sorted(
        selected,
        key=lambda item: (
            item["timestamp_seconds"], item["event_type"], item["source"]
        ),
    ))


def generate_moment_proposals(
    candidates: Sequence[EventCandidate],
    *,
    temporal_scope: TemporalScope | None,
    category_map: Mapping[str, str | Sequence[str]],
    contextual_evidence: Sequence[Mapping] = (),
) -> GenerationResult:
    """Create review proposals without guessing labels or temporal continuity.

    The observed interval is bounded by the first and last positive sightings.
    No padding or interpolation is added. Single-sighting candidates are
    withheld because the moment repository requires a non-zero interval.
    """
    if isinstance(candidates, (str, bytes)) or not isinstance(candidates, Sequence):
        raise ValueError("candidates must be a sequence")
    if not isinstance(category_map, Mapping):
        raise ValueError("category_map must be a mapping")

    proposals = []
    withheld = []
    for index, candidate in enumerate(candidates):
        if not isinstance(candidate, EventCandidate):
            raise TypeError("candidates must contain EventCandidate objects")
        detections = candidate.detections
        key = f"{candidate.event_type}:{candidate.source}:{index}"
        if len(detections) < 2:
            withheld.append((key, "insufficient_temporal_extent",
                             "At least two positive sightings are required."))
            continue
        categories = _categories_for(candidate.event_type, category_map)
        if not categories:
            withheld.append((key, "unmapped_event_type",
                             "No explicit library category mapping exists."))
            continue
        if temporal_scope is None:
            withheld.append((key, "unknown_temporal_scope",
                             "Video coverage is not known; temporal placement cannot be verified."))
            continue
        if not isinstance(temporal_scope, TemporalScope):
            raise TypeError("temporal_scope must be a TemporalScope or None")
        # EventCandidate stores non-positive observations inside its explicit
        # gaps. Reassemble them here so evidence and coverage checks retain
        # occlusion/unknown context instead of silently dropping it.
        observations_by_time = {
            item.timestamp_seconds: item for item in candidate.observations
        }
        for gap in candidate.gaps:
            for item in gap.observations:
                observations_by_time[item.timestamp_seconds] = item
        observations = tuple(
            observations_by_time[timestamp]
            for timestamp in sorted(observations_by_time)
        )
        if any(not _covered(item.timestamp_seconds, temporal_scope)
               for item in observations):
            withheld.append((key, "outside_video_coverage",
                             "One or more observations fall outside known video coverage."))
            continue

        start = detections[0].timestamp_seconds
        end = detections[-1].timestamp_seconds
        if end <= start:
            withheld.append((key, "insufficient_temporal_extent",
                             "The positive sightings do not define a non-zero interval."))
            continue
        evidence_items = []
        for item in observations:
            record = {
                "event_type": item.event_type,
                "source": item.source,
                "timestamp_seconds": item.timestamp_seconds,
                "state": item.state,
                "confidence": item.confidence,
            }
            for field_name in (
                "evidence_text", "matched_phrase",
                "evidence_start_seconds", "evidence_end_seconds",
            ):
                value = getattr(item, field_name, None)
                if value is not None:
                    record[field_name] = value
            evidence_items.append(record)
        evidence = tuple(evidence_items) + _contextual_evidence_for_interval(
            contextual_evidence,
            start=start,
            end=end,
            temporal_scope=temporal_scope,
        )
        proposals.append(MomentProposal(
            event_type=candidate.event_type,
            source=candidate.source,
            observed_start_seconds=start,
            observed_end_seconds=end,
            title=f"Evento detectado: {candidate.event_type}",
            categories=categories,
            evidence=evidence,
        ))
    return GenerationResult(tuple(proposals), tuple(withheld))
