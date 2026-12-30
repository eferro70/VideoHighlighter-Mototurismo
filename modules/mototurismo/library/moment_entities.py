"""Typed immutable records for Mototurismo moments."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Literal


ConfidenceBand = Literal["high", "intermediate", "low"]
ReviewStatus = Literal["pending_review", "approved", "rejected"]
EvidenceState = Literal["present", "occluded", "absent", "unknown"]
CategoryRole = Literal["primary", "secondary"]


def _non_empty(value: str, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")


def _seconds(value: float, field: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite non-negative number")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{field} must be a finite non-negative number")


def _interval(start: float, end: float, prefix: str) -> None:
    _seconds(start, f"{prefix}_start_seconds")
    _seconds(end, f"{prefix}_end_seconds")
    if end <= start:
        raise ValueError(f"{prefix} interval end must be greater than start")


def _optional_confidence(value: float | None, field: str) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be between 0 and 1 or None")
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f"{field} must be between 0 and 1 or None")


@dataclass(frozen=True)
class Moment:
    id: str
    video_id: str
    current_version_id: str | None
    review_status: ReviewStatus
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        for field in ("id", "video_id", "created_at", "updated_at"):
            _non_empty(getattr(self, field), field)
        if self.current_version_id is not None:
            _non_empty(self.current_version_id, "current_version_id")
        if self.review_status not in {"pending_review", "approved", "rejected"}:
            raise ValueError("review_status is invalid")


@dataclass(frozen=True)
class MomentVersion:
    id: str
    moment_id: str
    video_id: str
    snapshot_id: str
    version_number: int
    observed_start_seconds: float
    observed_end_seconds: float
    suggested_start_seconds: float
    suggested_end_seconds: float
    current_start_seconds: float
    current_end_seconds: float
    suggested_title: str
    current_title: str
    detector_confidence: float | None
    evidence_strength: float | None
    confidence_band: ConfidenceBand
    created_at: str

    def __post_init__(self) -> None:
        for field in (
            "id", "moment_id", "video_id", "snapshot_id",
            "suggested_title", "current_title", "created_at",
        ):
            _non_empty(getattr(self, field), field)
        if isinstance(self.version_number, bool) or not isinstance(self.version_number, int) or self.version_number < 1:
            raise ValueError("version_number must be a positive integer")
        _interval(self.observed_start_seconds, self.observed_end_seconds, "observed")
        _interval(self.suggested_start_seconds, self.suggested_end_seconds, "suggested")
        _interval(self.current_start_seconds, self.current_end_seconds, "current")
        _optional_confidence(self.detector_confidence, "detector_confidence")
        _optional_confidence(self.evidence_strength, "evidence_strength")
        if self.confidence_band not in {"high", "intermediate", "low"}:
            raise ValueError("confidence_band is invalid")


@dataclass(frozen=True)
class MomentEvidence:
    id: int
    moment_version_id: str
    snapshot_id: str
    event_type: str
    source: str
    timestamp_seconds: float
    state: EvidenceState
    confidence: float | None
    details_json: str | None = None

    def __post_init__(self) -> None:
        for field in ("moment_version_id", "snapshot_id", "event_type", "source"):
            _non_empty(getattr(self, field), field)
        _seconds(self.timestamp_seconds, "timestamp_seconds")
        _optional_confidence(self.confidence, "confidence")
        if self.state not in {"present", "occluded", "absent", "unknown"}:
            raise ValueError("state is invalid")
        if self.details_json is not None:
            try:
                details = json.loads(self.details_json)
            except (TypeError, ValueError) as exc:
                raise ValueError("details_json must contain a JSON object") from exc
            if not isinstance(details, dict):
                raise ValueError("details_json must contain a JSON object")

    @property
    def details(self) -> dict:
        """Return supplemental evidence fields without changing the core record."""
        return {} if self.details_json is None else json.loads(self.details_json)


@dataclass(frozen=True)
class MomentCategory:
    id: int
    moment_version_id: str
    category: str
    role: CategoryRole

    def __post_init__(self) -> None:
        _non_empty(self.moment_version_id, "moment_version_id")
        _non_empty(self.category, "category")
        if self.role not in {"primary", "secondary"}:
            raise ValueError("role must be primary or secondary")


@dataclass(frozen=True)
class MomentRevision:
    id: int
    moment_id: str
    moment_version_id: str | None
    action: str
    before_json: str | None
    after_json: str | None
    actor: str
    created_at: str

    def __post_init__(self) -> None:
        _non_empty(self.moment_id, "moment_id")
        _non_empty(self.action, "action")
        _non_empty(self.actor, "actor")
        _non_empty(self.created_at, "created_at")
        if self.moment_version_id is not None:
            _non_empty(self.moment_version_id, "moment_version_id")
