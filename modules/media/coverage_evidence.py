"""Immutable evidence and aggregation for verified temporal coverage."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from modules.mototurismo.library.temporal_scope import (
    TemporalInterval,
    normalise_intervals,
)


def _validate_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _validate_time(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number")

    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field} must be finite")
    return result


@dataclass(frozen=True)
class CoverageEvidence:
    """One individually preserved proof of completed processing."""

    stream: str
    start_seconds: float
    end_seconds: float
    producer: str
    evidence_type: str
    evidence_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.stream, str):
            raise TypeError("stream must be a string")
        if self.stream not in {"audio", "video"}:
            raise ValueError("stream must be audio or video")

        start = _validate_time(self.start_seconds, "start_seconds")
        end = _validate_time(self.end_seconds, "end_seconds")

        # Reuse the canonical interval contract.
        interval = TemporalInterval(start, end)

        object.__setattr__(self, "start_seconds", interval.start_seconds)
        object.__setattr__(self, "end_seconds", interval.end_seconds)
        object.__setattr__(
            self, "producer", _validate_text(self.producer, "producer")
        )
        object.__setattr__(
            self, "evidence_type",
            _validate_text(self.evidence_type, "evidence_type"),
        )

        if self.evidence_id is not None:
            object.__setattr__(
                self, "evidence_id",
                _validate_text(self.evidence_id, "evidence_id"),
            )

    @property
    def interval(self) -> TemporalInterval:
        return TemporalInterval(self.start_seconds, self.end_seconds)

    def to_dict(self) -> dict[str, Any]:
        return {
            "stream": self.stream,
            "start_seconds": self.start_seconds,
            "end_seconds": self.end_seconds,
            "producer": self.producer,
            "evidence_type": self.evidence_type,
            "evidence_id": self.evidence_id,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> CoverageEvidence:
        if not isinstance(value, Mapping):
            raise TypeError("evidence must be an object")

        expected = {
            "stream",
            "start_seconds",
            "end_seconds",
            "producer",
            "evidence_type",
            "evidence_id",
        }
        if set(value) != expected:
            raise ValueError("evidence fields mismatch")

        return cls(**dict(value))


@dataclass(frozen=True)
class CoverageResult:
    """Evidence history and coverage grouped by stream and producer."""

    evidence: tuple[CoverageEvidence, ...]
    coverage_by_source: Mapping[
        tuple[str, str, str], tuple[TemporalInterval, ...]
    ]
    gaps_by_source: Mapping[
        tuple[str, str, str], tuple[TemporalInterval, ...]
    ]
    requested: TemporalInterval | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.evidence, tuple) or any(
            not isinstance(item, CoverageEvidence) for item in self.evidence
        ):
            raise TypeError("evidence must be a tuple of CoverageEvidence")

        if self.requested is not None and not isinstance(
            self.requested, TemporalInterval
        ):
            raise TypeError("requested must be a TemporalInterval or None")

        coverage = self._validate_sources(
            self.coverage_by_source, "coverage_by_source"
        )
        gaps = self._validate_sources(self.gaps_by_source, "gaps_by_source")

        grouped = {}
        for item in self.evidence:
            key = (item.stream, item.producer, item.evidence_type)
            grouped.setdefault(key, []).append(item.interval)

        expected_keys = set(grouped)

        if set(coverage) != expected_keys:
            raise ValueError(
                "coverage sources must match the evidence history"
            )

        if self.requested is None:
            if gaps:
                raise ValueError("gaps require a requested interval")
        elif set(gaps) != expected_keys:
            raise ValueError(
                "gap sources must match the evidence history"
            )

        for key, intervals in grouped.items():
            expected_coverage = normalise_intervals(tuple(intervals))

            if self.requested is not None:
                clipped = []
                for interval in expected_coverage:
                    start = max(
                        interval.start_seconds,
                        self.requested.start_seconds,
                    )
                    end = min(
                        interval.end_seconds,
                        self.requested.end_seconds,
                    )
                    if start < end:
                        clipped.append(TemporalInterval(start, end))

                expected_coverage = normalise_intervals(tuple(clipped))

            if coverage[key] != expected_coverage:
                raise ValueError(
                    "coverage intervals do not match evidence history"
                )

            if self.requested is not None:
                expected_gaps = []
                cursor = self.requested.start_seconds

                for interval in expected_coverage:
                    if interval.start_seconds > cursor:
                        expected_gaps.append(
                            TemporalInterval(cursor, interval.start_seconds)
                        )
                    cursor = max(cursor, interval.end_seconds)

                if cursor < self.requested.end_seconds:
                    expected_gaps.append(
                        TemporalInterval(cursor, self.requested.end_seconds)
                    )

                if gaps[key] != tuple(expected_gaps):
                    raise ValueError(
                        "gaps must be the exact complement of coverage"
                    )

        object.__setattr__(
            self, "coverage_by_source", MappingProxyType(coverage)
        )
        object.__setattr__(
            self, "gaps_by_source", MappingProxyType(gaps)
        )

    @staticmethod
    def _validate_sources(value: Any, field: str) -> dict:
        if not isinstance(value, Mapping):
            raise TypeError(f"{field} must be a mapping")

        result = {}

        for key, intervals in value.items():
            if not isinstance(key, tuple) or len(key) != 3:
                raise TypeError(f"{field} keys must be 3-item tuples")

            stream, producer, evidence_type = key

            if not isinstance(stream, str):
                raise TypeError("source stream must be a string")
            if stream not in {"audio", "video"}:
                raise ValueError("source stream must be audio or video")

            normalized_key = (
                stream,
                _validate_text(producer, "producer"),
                _validate_text(evidence_type, "evidence_type"),
            )

            if normalized_key in result:
                raise ValueError(f"duplicate source in {field}")

            if not isinstance(intervals, tuple) or any(
                not isinstance(item, TemporalInterval) for item in intervals
            ):
                raise TypeError(
                    f"{field} values must be tuples of TemporalInterval"
                )

            previous_end = None
            for interval in intervals:
                if (
                    previous_end is not None
                    and interval.start_seconds < previous_end
                ):
                    raise ValueError(
                        f"{field} intervals must be ordered and non-overlapping"
                    )
                previous_end = interval.end_seconds

            result[normalized_key] = tuple(intervals)

        return result

    def to_dict(self) -> dict[str, Any]:
        sources = sorted(
            set(self.coverage_by_source) | set(self.gaps_by_source)
        )
        return {
            "requested": (
                self.requested.to_dict() if self.requested is not None else None
            ),
            "evidence": [item.to_dict() for item in self.evidence],
            "sources": [
                {
                    "stream": key[0],
                    "producer": key[1],
                    "evidence_type": key[2],
                    "coverage_intervals": [
                        interval.to_dict()
                        for interval in self.coverage_by_source.get(key, ())
                    ],
                    "gaps": [
                        interval.to_dict()
                        for interval in self.gaps_by_source.get(key, ())
                    ],
                }
                for key in sources
            ],
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> CoverageResult:
        if not isinstance(value, Mapping):
            raise TypeError("result must be an object")

        if set(value) != {"requested", "evidence", "sources"}:
            raise ValueError("result fields mismatch")

        raw_requested = value["requested"]
        requested = (
            TemporalInterval.from_dict(raw_requested)
            if raw_requested is not None
            else None
        )

        raw_evidence = value["evidence"]
        if not isinstance(raw_evidence, list):
            raise TypeError("evidence must be a list")

        evidence = tuple(
            CoverageEvidence.from_dict(item) for item in raw_evidence
        )

        raw_sources = value["sources"]
        if not isinstance(raw_sources, list):
            raise TypeError("sources must be a list")

        coverage = {}
        gaps = {}

        expected_source_fields = {
            "stream",
            "producer",
            "evidence_type",
            "coverage_intervals",
            "gaps",
        }

        for source in raw_sources:
            if not isinstance(source, Mapping):
                raise TypeError("each source must be an object")
            if set(source) != expected_source_fields:
                raise ValueError("source fields mismatch")

            key = (
                source["stream"],
                source["producer"],
                source["evidence_type"],
            )

            if key in coverage:
                raise ValueError("duplicate source")

            raw_coverage = source["coverage_intervals"]
            raw_gaps = source["gaps"]

            if not isinstance(raw_coverage, list):
                raise TypeError("coverage_intervals must be a list")
            if not isinstance(raw_gaps, list):
                raise TypeError("gaps must be a list")

            coverage[key] = tuple(
                TemporalInterval.from_dict(item) for item in raw_coverage
            )
            gaps[key] = tuple(
                TemporalInterval.from_dict(item) for item in raw_gaps
            )

        return cls(
            evidence=evidence,
            coverage_by_source=coverage,
            gaps_by_source=gaps,
            requested=requested,
        )


class CoverageEvidenceCollector:
    """Collect completed evidence without discarding its individual history."""

    def __init__(self) -> None:
        self._evidence: list[CoverageEvidence] = []

    @property
    def evidence(self) -> tuple[CoverageEvidence, ...]:
        return tuple(self._evidence)

    def add(self, evidence: CoverageEvidence) -> None:
        if not isinstance(evidence, CoverageEvidence):
            raise TypeError("evidence must be a CoverageEvidence")
        self._evidence.append(evidence)

    def build(
        self, requested: TemporalInterval | None = None
    ) -> CoverageResult:
        if requested is not None and not isinstance(requested, TemporalInterval):
            raise TypeError("requested must be a TemporalInterval or None")

        grouped: dict[
            tuple[str, str, str], list[TemporalInterval]
        ] = {}

        for item in self._evidence:
            key = (item.stream, item.producer, item.evidence_type)
            grouped.setdefault(key, []).append(item.interval)

        coverage_by_source = {}
        gaps_by_source = {}

        for key, intervals in grouped.items():
            normalised = normalise_intervals(tuple(intervals))

            if requested is None:
                coverage_by_source[key] = normalised
                continue

            clipped = []
            for interval in normalised:
                start = max(interval.start_seconds, requested.start_seconds)
                end = min(interval.end_seconds, requested.end_seconds)
                if start < end:
                    clipped.append(TemporalInterval(start, end))

            coverage = normalise_intervals(tuple(clipped))
            coverage_by_source[key] = coverage

            gaps = []
            cursor = requested.start_seconds

            for interval in coverage:
                if interval.start_seconds > cursor:
                    gaps.append(
                        TemporalInterval(cursor, interval.start_seconds)
                    )
                cursor = max(cursor, interval.end_seconds)

            if cursor < requested.end_seconds:
                gaps.append(TemporalInterval(cursor, requested.end_seconds))

            gaps_by_source[key] = tuple(gaps)

        return CoverageResult(
            evidence=tuple(self._evidence),
            coverage_by_source=coverage_by_source,
            gaps_by_source=gaps_by_source,
            requested=requested,
        )
