"""Temporal grouping of sparse event observations without inventing continuity.

This module does not detect events. It groups observations supplied by an
upstream detector or human annotator. A candidate is a temporal association,
not proof that an event remained continuously visible between observations.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable


_OBSERVATION_STATES = {"present", "occluded", "absent", "unknown"}
_GAP_KINDS = {"occluded", "unknown", "mixed", "unobserved"}
# Production snapshots use a 2-second gap; 5 seconds caps older supported
# timelines while preventing unbounded gaps from merging separate events.
MAX_EVENT_GAP_SECONDS = 5.0


def _text(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _time(value: float, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number")
    try:
        result = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError(f"{field} must be finite") from exc
    if not math.isfinite(result):
        raise ValueError(f"{field} must be finite")
    if result < 0:
        raise ValueError(f"{field} must be non-negative")
    return result


@dataclass(frozen=True)
class EventObservation:
    """One timestamped observation; state describes observability, not truth."""

    event_type: str
    timestamp_seconds: float
    state: str
    source: str
    confidence: float | None = None
    evidence_text: str | None = None
    matched_phrase: str | None = None
    evidence_start_seconds: float | None = None
    evidence_end_seconds: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "event_type", _text(self.event_type, "event_type"))
        object.__setattr__(self, "source", _text(self.source, "source"))
        object.__setattr__(
            self, "timestamp_seconds",
            _time(self.timestamp_seconds, "timestamp_seconds"),
        )
        if not isinstance(self.state, str) or self.state not in _OBSERVATION_STATES:
            raise ValueError(
                f"state must be one of {sorted(_OBSERVATION_STATES)}"
            )
        if self.confidence is not None:
            confidence = self.confidence
            if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
                raise TypeError("confidence must be a number or None")
            try:
                confidence = float(confidence)
            except (OverflowError, ValueError) as exc:
                raise ValueError("confidence must be finite and between 0 and 1") from exc
            if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
                raise ValueError("confidence must be finite and between 0 and 1")
            object.__setattr__(self, "confidence", confidence)

        for field_name in ("evidence_text", "matched_phrase"):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(self, field_name, _text(value, field_name))

        evidence_start = self.evidence_start_seconds
        evidence_end = self.evidence_end_seconds
        if (evidence_start is None) != (evidence_end is None):
            raise ValueError(
                "evidence_start_seconds and evidence_end_seconds must be supplied together"
            )
        if evidence_start is not None:
            evidence_start = _time(evidence_start, "evidence_start_seconds")
            evidence_end = _time(evidence_end, "evidence_end_seconds")
            if evidence_end < evidence_start:
                raise ValueError("evidence_end_seconds must not precede evidence_start_seconds")
            object.__setattr__(self, "evidence_start_seconds", evidence_start)
            object.__setattr__(self, "evidence_end_seconds", evidence_end)

    def to_dict(self) -> dict:
        result = {
            "event_type": self.event_type,
            "timestamp_seconds": self.timestamp_seconds,
            "state": self.state,
            "source": self.source,
            "confidence": self.confidence,
        }
        for field_name in (
            "evidence_text", "matched_phrase",
            "evidence_start_seconds", "evidence_end_seconds",
        ):
            value = getattr(self, field_name)
            if value is not None:
                result[field_name] = value
        return result

    @classmethod
    def from_dict(cls, value) -> "EventObservation":
        if not isinstance(value, dict):
            raise TypeError("observation must be an object")
        required = {
            "event_type", "timestamp_seconds", "state", "source", "confidence"
        }
        optional = {
            "evidence_text", "matched_phrase",
            "evidence_start_seconds", "evidence_end_seconds",
        }
        if not required.issubset(value) or not set(value).issubset(required | optional):
            raise ValueError("observation fields mismatch")
        return cls(**value)


@dataclass(frozen=True)
class EventGap:
    """A gap between positive observations, explicitly classified as observed."""

    start_seconds: float
    end_seconds: float
    kind: str
    observations: tuple[EventObservation, ...]

    def __post_init__(self) -> None:
        start = _time(self.start_seconds, "start_seconds")
        end = _time(self.end_seconds, "end_seconds")
        if end <= start:
            raise ValueError("gap end_seconds must be greater than start_seconds")
        if not isinstance(self.kind, str) or self.kind not in _GAP_KINDS:
            raise ValueError(f"kind must be one of {sorted(_GAP_KINDS)}")
        if not isinstance(self.observations, tuple) or any(
            not isinstance(item, EventObservation) or item.state == "present"
            for item in self.observations
        ):
            raise TypeError("gap observations must be a tuple of non-present observations")
        if any(
            item.timestamp_seconds <= start or item.timestamp_seconds >= end
            for item in self.observations
        ):
            raise ValueError("gap observations must be strictly inside the gap")
        object.__setattr__(self, "start_seconds", start)
        object.__setattr__(self, "end_seconds", end)

    def to_dict(self) -> dict:
        return {
            "start_seconds": self.start_seconds,
            "end_seconds": self.end_seconds,
            "kind": self.kind,
            "observations": [item.to_dict() for item in self.observations],
        }


@dataclass(frozen=True)
class EventCandidate:
    """A group of nearby positive observations with gaps kept explicit."""

    event_type: str
    source: str
    observations: tuple[EventObservation, ...]
    gaps: tuple[EventGap, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "event_type", _text(self.event_type, "event_type"))
        object.__setattr__(self, "source", _text(self.source, "source"))
        if not isinstance(self.observations, tuple) or any(
            not isinstance(item, EventObservation) for item in self.observations
        ):
            raise TypeError("observations must be a tuple of EventObservation")
        if not isinstance(self.gaps, tuple) or any(
            not isinstance(item, EventGap) for item in self.gaps
        ):
            raise TypeError("gaps must be a tuple of EventGap")
        if not any(item.state == "present" for item in self.observations):
            raise ValueError("an event candidate requires a positive observation")
        if any(
            item.event_type != self.event_type or item.source != self.source
            for item in self.observations
        ):
            raise ValueError("candidate observations must share event_type and source")

    def to_dict(self) -> dict:
        return {
            "event_type": self.event_type,
            "source": self.source,
            "observations": [item.to_dict() for item in self.observations],
            "detections": [item.to_dict() for item in self.detections],
            "gaps": [item.to_dict() for item in self.gaps],
            "first_seen_seconds": self.first_seen_seconds,
            "last_seen_seconds": self.last_seen_seconds,
            "span_seconds": self.span_seconds,
        }

    @property
    def detections(self) -> tuple[EventObservation, ...]:
        """Positive observations only; no interpolation across gaps."""
        return tuple(item for item in self.observations if item.state == "present")

    @property
    def first_seen_seconds(self) -> float:
        return self.detections[0].timestamp_seconds

    @property
    def last_seen_seconds(self) -> float:
        return self.detections[-1].timestamp_seconds

    @property
    def span_seconds(self) -> float:
        """Elapsed time between first and last sightings, not visible duration."""
        return self.last_seen_seconds - self.first_seen_seconds


def _gap_kind(observations: tuple[EventObservation, ...]) -> str:
    states = {item.state for item in observations}
    if not states:
        return "unobserved"
    if states == {"occluded"}:
        return "occluded"
    if states == {"unknown"}:
        return "unknown"
    return "mixed"


def group_event_observations(
    observations: Iterable[EventObservation],
    *,
    max_gap_seconds: float,
) -> tuple[EventCandidate, ...]:
    """Group nearby sightings, bridging only unknown/occluded gaps.

    Explicit 'absent' observations split candidates. Gaps longer than
    max_gap_seconds also split candidates. Unknown and occluded observations
    may be retained inside a candidate, but never become positive detections.
    """
    max_gap = _time(max_gap_seconds, "max_gap_seconds")
    if max_gap <= 0 or max_gap > MAX_EVENT_GAP_SECONDS:
        raise ValueError(
            f"max_gap_seconds must be greater than 0 and no more than "
            f"{MAX_EVENT_GAP_SECONDS:g}"
        )
    items = tuple(observations)
    if any(not isinstance(item, EventObservation) for item in items):
        raise TypeError("observations must contain EventObservation objects")

    grouped: dict[tuple[str, str], list[EventObservation]] = {}
    for item in items:
        grouped.setdefault((item.event_type, item.source), []).append(item)

    candidates: list[EventCandidate] = []
    for (event_type, source), source_items in grouped.items():
        ordered = sorted(source_items, key=lambda item: item.timestamp_seconds)
        timestamps = [item.timestamp_seconds for item in ordered]
        if len(timestamps) != len(set(timestamps)):
            raise ValueError(
                "observations for the same event/source must have unique timestamps"
            )
        current_detections: list[EventObservation] = []
        current_context: list[EventObservation] = []
        current_gaps: list[EventGap] = []

        def finish() -> None:
            if current_detections:
                candidates.append(
                    EventCandidate(
                        event_type=event_type,
                        source=source,
                        observations=tuple(sorted(
                            current_detections + current_context,
                            key=lambda item: item.timestamp_seconds,
                        )),
                        gaps=tuple(current_gaps),
                    )
                )

        for item in ordered:
            if item.state != "present":
                if current_detections:
                    current_context.append(item)
                continue

            if not current_detections:
                current_detections.append(item)
                continue

            previous = current_detections[-1]
            gap_seconds = item.timestamp_seconds - previous.timestamp_seconds
            if gap_seconds <= 0:
                raise ValueError(
                    "observations for the same event/source must have unique timestamps"
                )

            blocked_by_absence = any(
                context.state == "absent" for context in current_context
            )
            if gap_seconds <= max_gap and not blocked_by_absence:
                context_tuple = tuple(current_context)
                current_gaps.append(EventGap(
                    start_seconds=previous.timestamp_seconds,
                    end_seconds=item.timestamp_seconds,
                    kind=_gap_kind(context_tuple),
                    observations=context_tuple,
                ))
                current_detections.append(item)
                current_context.clear()
            else:
                finish()
                current_detections.clear()
                current_context.clear()
                current_gaps.clear()
                current_detections.append(item)

        finish()

    return tuple(sorted(
        candidates,
        key=lambda candidate: (
            candidate.first_seen_seconds,
            candidate.event_type,
            candidate.source,
        ),
    ))
