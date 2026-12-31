"""Transactional persistence for Mototurismo moment candidates."""

from __future__ import annotations

import json
import math
import sqlite3
import uuid
from contextlib import nullcontext
from collections.abc import Mapping, Sequence
from typing import Any

from modules.mototurismo.library.database import transaction, utc_now
from modules.mototurismo.library.moment_entities import (
    Moment,
    MomentCategory,
    MomentEvidence,
    MomentRevision,
    MomentVersion,
)

_ALLOWED_ACTIONS = {
    "created", "interval", "category", "title",
    "approved", "rejected", "reopened", "reanalysis", "other",
}
_ALLOWED_STATES = {"present", "occluded", "absent", "unknown"}
_ALLOWED_BANDS = {"high", "intermediate", "low"}
_ALLOWED_ROLES = {"primary", "secondary"}
_UNSET = object()


def _required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _seconds(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite non-negative number")
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise ValueError(f"{field} must be a finite non-negative number")
    return result


def _interval(start: object, end: object, field: str) -> tuple[float, float]:
    first = _seconds(start, f"{field}_start_seconds")
    last = _seconds(end, f"{field}_end_seconds")
    if last <= first:
        raise ValueError(f"{field} interval end must be greater than start")
    return first, last


def _confidence(value: object, field: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be between 0 and 1 or None")
    result = float(value)
    if not math.isfinite(result) or not 0 <= result <= 1:
        raise ValueError(f"{field} must be between 0 and 1 or None")
    return result


def _json_object(value: Mapping[str, Any] | None, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, Mapping) or any(not isinstance(k, str) for k in value):
        raise ValueError(f"{field} must be a mapping with string keys")
    try:
        return json.dumps(
            dict(value), ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must contain JSON-compatible values") from exc


def _moment(row: sqlite3.Row | None) -> Moment | None:
    return None if row is None else Moment(**dict(row))


def _version(row: sqlite3.Row | None) -> MomentVersion | None:
    return None if row is None else MomentVersion(**dict(row))


def _evidence(row: sqlite3.Row) -> MomentEvidence:
    return MomentEvidence(**dict(row))


def _category(row: sqlite3.Row) -> MomentCategory:
    return MomentCategory(**dict(row))


def _revision(row: sqlite3.Row) -> MomentRevision:
    return MomentRevision(**dict(row))


class MomentRepository:
    """Persist immutable moment versions and their complete audit trail."""

    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def create(
        self,
        *,
        video_id: str,
        snapshot_id: str,
        observed_start_seconds: float,
        observed_end_seconds: float,
        suggested_start_seconds: float,
        suggested_end_seconds: float,
        title: str,
        categories: Sequence[Mapping[str, str]],
        evidence: Sequence[Mapping[str, Any]] = (),
        detector_confidence: float | None = None,
        evidence_strength: float | None = None,
        confidence_band: str = "intermediate",
        actor: str = "system",
        moment_id: str | None = None,
        version_id: str | None = None,
        _transactional: bool = True,
    ) -> Moment:
        video_id = _required_text(video_id, "video_id")
        snapshot_id = _required_text(snapshot_id, "snapshot_id")
        title = _required_text(title, "title")
        actor = _required_text(actor, "actor")
        observed = _interval(observed_start_seconds, observed_end_seconds, "observed")
        suggested = _interval(suggested_start_seconds, suggested_end_seconds, "suggested")
        detector_confidence = _confidence(detector_confidence, "detector_confidence")
        evidence_strength = _confidence(evidence_strength, "evidence_strength")
        if confidence_band not in _ALLOWED_BANDS:
            raise ValueError("confidence_band is invalid")
        clean_categories = self._normalise_categories(categories)
        clean_evidence = self._normalise_evidence(evidence)
        now = utc_now()
        identifier = _required_text(moment_id, "moment_id") if moment_id else str(uuid.uuid4())
        version_identifier = _required_text(version_id, "version_id") if version_id else str(uuid.uuid4())

        context = transaction(self.connection) if _transactional else nullcontext()
        with context:
            snapshot = self.connection.execute(
                """
                SELECT 1 FROM analysis_snapshots
                WHERE id = ? AND video_id = ?
                  AND status = 'completed' AND validation_state = 'validated'
                """,
                (snapshot_id, video_id),
            ).fetchone()
            if snapshot is None:
                raise ValueError("snapshot must be completed and validated for the video")
            self.connection.execute(
                """
                INSERT INTO moments(
                    id, video_id, current_version_id, review_status, created_at, updated_at
                ) VALUES (?, ?, NULL, 'pending_review', ?, ?)
                """,
                (identifier, video_id, now, now),
            )
            self._insert_version(
                version_id=version_identifier, moment_id=identifier,
                video_id=video_id, snapshot_id=snapshot_id, version_number=1,
                observed=observed, suggested=suggested, current=suggested,
                suggested_title=title, current_title=title,
                detector_confidence=detector_confidence,
                evidence_strength=evidence_strength, confidence_band=confidence_band,
                categories=clean_categories, evidence=clean_evidence,
            )
            self.connection.execute(
                "UPDATE moments SET current_version_id = ? WHERE id = ?",
                (version_identifier, identifier),
            )
            self._insert_revision(
                identifier, version_identifier, "created", None,
                {"review_status": "pending_review", "version_id": version_identifier},
                actor, now,
            )
        result = self.get(identifier)
        if result is None:
            raise RuntimeError("Created moment could not be read back")
        return result

    def get(self, moment_id: str) -> Moment | None:
        return _moment(self.connection.execute(
            "SELECT * FROM moments WHERE id = ?", (moment_id,)
        ).fetchone())

    def get_version(self, version_id: str) -> MomentVersion | None:
        return _version(self.connection.execute(
            "SELECT * FROM moment_versions WHERE id = ?", (version_id,)
        ).fetchone())

    def get_current_version(self, moment_id: str) -> MomentVersion | None:
        return _version(self.connection.execute(
            """
            SELECT version.* FROM moments AS moment
            JOIN moment_versions AS version
              ON version.id = moment.current_version_id
            WHERE moment.id = ?
            """,
            (moment_id,),
        ).fetchone())

    def list_for_video(
        self, video_id: str, *, review_status: str | None = None
    ) -> list[Moment]:
        if review_status is not None and review_status not in {
            "pending_review", "approved", "rejected"
        }:
            raise ValueError("review_status is invalid")
        sql = "SELECT * FROM moments WHERE video_id = ?"
        params: tuple[Any, ...] = (video_id,)
        if review_status is not None:
            sql += " AND review_status = ?"
            params += (review_status,)
        sql += " ORDER BY created_at, id"
        return [
            item for row in self.connection.execute(sql, params).fetchall()
            if (item := _moment(row)) is not None
        ]

    def list_versions(self, moment_id: str) -> list[MomentVersion]:
        rows = self.connection.execute(
            """
            SELECT * FROM moment_versions
            WHERE moment_id = ? ORDER BY version_number, id
            """,
            (moment_id,),
        ).fetchall()
        return [item for row in rows if (item := _version(row)) is not None]

    def list_evidence(self, version_id: str) -> list[MomentEvidence]:
        rows = self.connection.execute(
            """
            SELECT * FROM moment_evidence
            WHERE moment_version_id = ? ORDER BY timestamp_seconds, id
            """,
            (version_id,),
        ).fetchall()
        return [_evidence(row) for row in rows]

    def list_categories(self, version_id: str) -> list[MomentCategory]:
        rows = self.connection.execute(
            """
            SELECT * FROM moment_categories
            WHERE moment_version_id = ?
            ORDER BY CASE role WHEN 'primary' THEN 0 ELSE 1 END, category
            """,
            (version_id,),
        ).fetchall()
        return [_category(row) for row in rows]

    def list_history(self, moment_id: str) -> list[MomentRevision]:
        rows = self.connection.execute(
            """
            SELECT * FROM moment_revision_history
            WHERE moment_id = ? ORDER BY id
            """,
            (moment_id,),
        ).fetchall()
        return [_revision(row) for row in rows]

    def revise(
        self,
        moment_id: str,
        *,
        actor: str,
        start_seconds: float | None = None,
        end_seconds: float | None = None,
        title: str | None = None,
        categories: Sequence[Mapping[str, str]] | None = None,
        version_id: str | None = None,
    ) -> Moment:
        actor = _required_text(actor, "actor")
        if (start_seconds is None) != (end_seconds is None):
            raise ValueError("start_seconds and end_seconds must be provided together")
        requested_interval = (
            None if start_seconds is None else _interval(start_seconds, end_seconds, "current")
        )
        clean_title = None if title is None else _required_text(title, "title")
        clean_categories = (
            None if categories is None else self._normalise_categories(categories)
        )
        if requested_interval is None and clean_title is None and clean_categories is None:
            raise ValueError("At least one moment field must be changed")
        identifier = _required_text(version_id, "version_id") if version_id else str(uuid.uuid4())
        now = utc_now()

        with transaction(self.connection):
            moment = self.get(moment_id)
            if moment is None:
                raise KeyError(f"Unknown moment: {moment_id}")
            if moment.review_status == "rejected":
                raise ValueError("Rejected moments must be explicitly reopened before editing")
            previous = self.get_current_version(moment_id)
            if previous is None:
                raise RuntimeError("Moment has no current version")
            old_categories = self.list_categories(previous.id)
            old_evidence = self.list_evidence(previous.id)
            current = (
                (previous.current_start_seconds, previous.current_end_seconds)
                if requested_interval is None else requested_interval
            )
            new_title = previous.current_title if clean_title is None else clean_title
            category_values = (
                [{"category": item.category, "role": item.role} for item in old_categories]
                if clean_categories is None else clean_categories
            )
            evidence_values = self._normalise_evidence([
                {
                    "event_type": item.event_type, "source": item.source,
                    **item.details,
                    "timestamp_seconds": item.timestamp_seconds,
                    "state": item.state, "confidence": item.confidence,
                }
                for item in old_evidence
            ])
            new_number = self._next_version_number(moment_id)
            self._insert_version(
                version_id=identifier, moment_id=moment_id, video_id=previous.video_id,
                snapshot_id=previous.snapshot_id, version_number=new_number,
                observed=(previous.observed_start_seconds, previous.observed_end_seconds),
                suggested=(previous.suggested_start_seconds, previous.suggested_end_seconds),
                current=current, suggested_title=previous.suggested_title,
                current_title=new_title, detector_confidence=previous.detector_confidence,
                evidence_strength=previous.evidence_strength,
                confidence_band=previous.confidence_band,
                categories=category_values, evidence=evidence_values,
            )
            self.connection.execute(
                "UPDATE moments SET current_version_id = ?, updated_at = ? WHERE id = ?",
                (identifier, now, moment_id),
            )
            changed = []
            if requested_interval is not None:
                changed.append("interval")
            if clean_title is not None:
                changed.append("title")
            if clean_categories is not None:
                changed.append("category")
            action = changed[0] if len(changed) == 1 else "other"
            self._insert_revision(
                moment_id, identifier, action,
                self._version_state(previous, old_categories),
                self._version_state(self.get_version(identifier), self.list_categories(identifier)),
                actor, now,
            )
        result = self.get(moment_id)
        if result is None:
            raise RuntimeError("Revised moment could not be read back")
        return result

    def set_review_status(
        self,
        moment_id: str,
        status: str,
        *,
        actor: str,
        _transactional: bool = True,
    ) -> Moment:
        actor = _required_text(actor, "actor")
        if status not in {"approved", "rejected", "pending_review"}:
            raise ValueError("review status is invalid")
        now = utc_now()
        context = transaction(self.connection) if _transactional else nullcontext()
        with context:
            moment = self.get(moment_id)
            if moment is None:
                raise KeyError(f"Unknown moment: {moment_id}")
            if moment.review_status == status:
                return moment
            if moment.review_status == "rejected" and status != "pending_review":
                raise ValueError("Rejected moments can only be explicitly reopened")
            if status == "pending_review" and moment.review_status != "rejected":
                raise ValueError("Only rejected moments can be reopened")
            action = "reopened" if status == "pending_review" else status
            self.connection.execute(
                "UPDATE moments SET review_status = ?, updated_at = ? WHERE id = ?",
                (status, now, moment_id),
            )
            self._insert_revision(
                moment_id, moment.current_version_id, action,
                {"review_status": moment.review_status},
                {"review_status": status}, actor, now,
            )
        result = self.get(moment_id)
        if result is None:
            raise RuntimeError("Updated moment could not be read back")
        return result

    def reconcile(
        self,
        moment_id: str,
        *,
        snapshot_id: str,
        observed_start_seconds: float,
        observed_end_seconds: float,
        suggested_start_seconds: float,
        suggested_end_seconds: float,
        title: str,
        categories: Sequence[Mapping[str, str]],
        evidence: Sequence[Mapping[str, Any]] = (),
        detector_confidence: float | None = None,
        evidence_strength: float | None = None,
        confidence_band: str = "intermediate",
        actor: str = "system",
        version_id: str | None = None,
        _transactional: bool = True,
    ) -> Moment:
        """Attach a newly matched analysis to an existing identity.

        Identity matching is intentionally the caller's responsibility. Rejected
        and approved decisions remain current; pending human edits are retained.
        """
        moment_id = _required_text(moment_id, "moment_id")
        snapshot_id = _required_text(snapshot_id, "snapshot_id")
        actor = _required_text(actor, "actor")
        title = _required_text(title, "title")
        observed = _interval(observed_start_seconds, observed_end_seconds, "observed")
        suggested = _interval(suggested_start_seconds, suggested_end_seconds, "suggested")
        detector_confidence = _confidence(detector_confidence, "detector_confidence")
        evidence_strength = _confidence(evidence_strength, "evidence_strength")
        if confidence_band not in _ALLOWED_BANDS:
            raise ValueError("confidence_band is invalid")
        incoming_categories = self._normalise_categories(categories)
        incoming_evidence = self._normalise_evidence(evidence)
        identifier = _required_text(version_id, "version_id") if version_id else str(uuid.uuid4())
        now = utc_now()

        context = transaction(self.connection) if _transactional else nullcontext()
        with context:
            moment = self.get(moment_id)
            if moment is None:
                raise KeyError(f"Unknown moment: {moment_id}")
            previous = self.get_current_version(moment_id)
            if previous is None:
                raise RuntimeError("Moment has no current version")
            snapshot = self.connection.execute(
                """
                SELECT 1 FROM analysis_snapshots
                WHERE id = ? AND video_id = ?
                  AND status = 'completed' AND validation_state = 'validated'
                """,
                (snapshot_id, moment.video_id),
            ).fetchone()
            if snapshot is None:
                raise ValueError("snapshot must be completed and validated for the moment video")

            # A moment may receive at most one reconciliation version per snapshot.
            # This makes retries safe without inferring any cross-snapshot identity.
            already_reconciled = self.connection.execute(
                """
                SELECT 1 FROM moment_versions
                WHERE moment_id = ? AND snapshot_id = ?
                LIMIT 1
                """,
                (moment_id, snapshot_id),
            ).fetchone()
            if already_reconciled is not None:
                return moment

            previous_categories = self.list_categories(previous.id)
            previous_evidence = self.list_evidence(previous.id)
            # A prior human category edit remains authoritative across later
            # machine-generated versions; checking only the latest version would
            # lose that provenance after the first reanalysis.
            category_was_edited = any(
                item.action in {"category", "other"}
                for item in self.list_history(moment_id)
            )
            human_interval_or_title_edit = (
                previous.current_start_seconds != previous.suggested_start_seconds
                or previous.current_end_seconds != previous.suggested_end_seconds
                or previous.current_title != previous.suggested_title
            )
            protected_decision = moment.review_status in {"approved", "rejected"}
            preserve_human = protected_decision or human_interval_or_title_edit or category_was_edited
            current = (
                (previous.current_start_seconds, previous.current_end_seconds)
                if preserve_human else suggested
            )
            current_title = previous.current_title if preserve_human else title
            category_values = (
                [{"category": item.category, "role": item.role} for item in previous_categories]
                if preserve_human else incoming_categories
            )
            new_number = self._next_version_number(moment_id)
            self._insert_version(
                version_id=identifier, moment_id=moment_id, video_id=moment.video_id,
                snapshot_id=snapshot_id, version_number=new_number,
                observed=observed, suggested=suggested, current=current,
                suggested_title=title, current_title=current_title,
                detector_confidence=detector_confidence,
                evidence_strength=evidence_strength, confidence_band=confidence_band,
                categories=category_values, evidence=incoming_evidence,
            )
            if not protected_decision:
                self.connection.execute(
                    "UPDATE moments SET current_version_id = ?, updated_at = ? WHERE id = ?",
                    (identifier, now, moment_id),
                )
            else:
                self.connection.execute(
                    "UPDATE moments SET updated_at = ? WHERE id = ?",
                    (now, moment_id),
                )
            self._insert_revision(
                moment_id, identifier, "reanalysis",
                {
                    "snapshot_id": previous.snapshot_id,
                    "review_status": moment.review_status,
                    "current_version_id": previous.id,
                },
                {
                    "snapshot_id": snapshot_id,
                    "review_status": moment.review_status,
                    "current_version_id": identifier if not protected_decision else previous.id,
                    "human_edits_preserved": preserve_human,
                },
                actor, now,
            )
        result = self.get(moment_id)
        if result is None:
            raise RuntimeError("Reconciled moment could not be read back")
        return result

    def _insert_version(
        self, *, version_id: str, moment_id: str, video_id: str,
        snapshot_id: str, version_number: int,
        observed: tuple[float, float], suggested: tuple[float, float],
        current: tuple[float, float], suggested_title: str, current_title: str,
        detector_confidence: float | None, evidence_strength: float | None,
        confidence_band: str, categories: Sequence[Mapping[str, str]],
        evidence: Sequence[Mapping[str, Any]],
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO moment_versions(
                id, moment_id, video_id, snapshot_id, version_number,
                observed_start_seconds, observed_end_seconds,
                suggested_start_seconds, suggested_end_seconds,
                current_start_seconds, current_end_seconds,
                suggested_title, current_title, detector_confidence,
                evidence_strength, confidence_band, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version_id, moment_id, video_id, snapshot_id, version_number,
                *observed, *suggested, *current, suggested_title, current_title,
                detector_confidence, evidence_strength, confidence_band, utc_now(),
            ),
        )
        self._insert_categories(version_id, categories)
        self._insert_evidence(version_id, snapshot_id, evidence)

    def _insert_categories(
        self, version_id: str, categories: Sequence[Mapping[str, str]]
    ) -> None:
        if sum(item["role"] == "primary" for item in categories) != 1:
            raise ValueError("Each moment version must have exactly one primary category")
        for item in categories:
            self.connection.execute(
                """
                INSERT INTO moment_categories(moment_version_id, category, role)
                VALUES (?, ?, ?)
                """,
                (version_id, item["category"], item["role"]),
            )

    def _insert_evidence(
        self, version_id: str, snapshot_id: str,
        evidence: Sequence[Mapping[str, Any]],
    ) -> None:
        for item in evidence:
            self.connection.execute(
                """
                INSERT INTO moment_evidence(
                    moment_version_id, snapshot_id, event_type, source,
                    timestamp_seconds, state, confidence, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id, snapshot_id, item["event_type"], item["source"],
                    item["timestamp_seconds"], item["state"], item["confidence"],
                    item.get("details_json"),
                ),
            )

    @staticmethod
    def _normalise_categories(
        categories: Sequence[Mapping[str, str]],
    ) -> list[dict[str, str]]:
        if isinstance(categories, (str, bytes)) or not isinstance(categories, Sequence):
            raise ValueError("categories must be a sequence")
        result = []
        seen = set()
        for item in categories:
            if not isinstance(item, Mapping):
                raise ValueError("each category must be a mapping")
            category = _required_text(item.get("category"), "category")
            role = item.get("role")
            if role not in _ALLOWED_ROLES:
                raise ValueError("category role must be primary or secondary")
            if category in seen:
                raise ValueError("category names must be unique within a moment version")
            seen.add(category)
            result.append({"category": category, "role": role})
        if sum(item["role"] == "primary" for item in result) != 1:
            raise ValueError("Each moment version must have exactly one primary category")
        return result

    @staticmethod
    def _normalise_evidence(
        evidence: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        if isinstance(evidence, (str, bytes)) or not isinstance(evidence, Sequence):
            raise ValueError("evidence must be a sequence")
        result = []
        seen = set()
        for item in evidence:
            if not isinstance(item, Mapping):
                raise ValueError("each evidence item must be a mapping")
            event_type = _required_text(item.get("event_type"), "event_type")
            source = _required_text(item.get("source"), "source")
            timestamp = _seconds(item.get("timestamp_seconds"), "timestamp_seconds")
            state = item.get("state")
            if state not in _ALLOWED_STATES:
                raise ValueError("evidence state is invalid")
            confidence = _confidence(item.get("confidence"), "confidence")
            key = (event_type, source, timestamp, state)
            if key in seen:
                raise ValueError("duplicate evidence observations are not allowed")
            seen.add(key)
            core_fields = {
                "event_type", "source", "timestamp_seconds", "state", "confidence"
            }
            details = {
                key: value for key, value in item.items() if key not in core_fields
            }
            details_json = _json_object(
                details if details else None, "evidence details"
            )
            result.append({
                "event_type": event_type, "source": source,
                "timestamp_seconds": timestamp, "state": state,
                "confidence": confidence, "details_json": details_json,
            })
        return result

    def _next_version_number(self, moment_id: str) -> int:
        row = self.connection.execute(
            "SELECT COALESCE(MAX(version_number), 0) + 1 FROM moment_versions WHERE moment_id = ?",
            (moment_id,),
        ).fetchone()
        return int(row[0])

    def _insert_revision(
        self, moment_id: str, version_id: str | None, action: str,
        before: Mapping[str, Any] | None, after: Mapping[str, Any] | None,
        actor: str, created_at: str,
    ) -> None:
        if action not in _ALLOWED_ACTIONS:
            raise ValueError("revision action is invalid")
        self.connection.execute(
            """
            INSERT INTO moment_revision_history(
                moment_id, moment_version_id, action, before_json,
                after_json, actor, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                moment_id, version_id, action, _json_object(before, "before"),
                _json_object(after, "after"), actor, created_at,
            ),
        )

    @staticmethod
    def _version_state(
        version: MomentVersion | None, categories: Sequence[MomentCategory]
    ) -> dict[str, Any]:
        if version is None:
            raise RuntimeError("Moment version could not be read back")
        return {
            "start_seconds": version.current_start_seconds,
            "end_seconds": version.current_end_seconds,
            "title": version.current_title,
            "categories": [
                {"category": item.category, "role": item.role}
                for item in categories
            ],
        }
