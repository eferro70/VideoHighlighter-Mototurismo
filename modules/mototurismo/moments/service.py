"""Application service for reviewing and reconciling Mototurismo moments."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Mapping, Sequence
from typing import Any

from modules.mototurismo.library.moment_entities import (
    Moment, MomentCategory, MomentEvidence, MomentRevision, MomentVersion,
)
from modules.mototurismo.library.entities import AnalysisSnapshot
from modules.mototurismo.library.repositories.analysis_snapshots import AnalysisSnapshotRepository
from modules.mototurismo.library.repositories.moments import MomentRepository
from modules.media.event_timeline import EventCandidate, EventGap, EventObservation
from modules.mototurismo.moments.candidate_generator import (
    GenerationResult, generate_moment_proposals,
)



_GENERATED_MOMENT_NAMESPACE = uuid.UUID("f04e37a2-cb86-4c99-ae77-7d3a02d019bc")


@dataclass(frozen=True)
class SnapshotGenerationResult:
    """Persisted proposals plus candidates already generated for this snapshot."""

    snapshot_id: str
    video_id: str
    created_moments: tuple[Moment, ...]
    existing_moment_ids: tuple[str, ...]
    generation: GenerationResult


@dataclass(frozen=True)
class SnapshotReconciliationResult:
    """Explicitly matched proposals reconciled; all other indices remain unmatched."""

    snapshot_id: str
    video_id: str
    reconciled_moments: tuple[Moment, ...]
    unmatched_proposal_indices: tuple[int, ...]
    generation: GenerationResult


def _reject_json_constant(value: str) -> None:
    raise ValueError("Snapshot payload contains an invalid JSON number: " + value)


def _read_validated_snapshot(snapshot: AnalysisSnapshot) -> Mapping[str, Any]:
    """Read a completed snapshot only while its payload still matches its checksum."""
    if snapshot.status != "completed" or snapshot.validation_state != "validated":
        raise ValueError("snapshot must be completed and validated")
    if not snapshot.payload_ref or not snapshot.content_checksum:
        raise ValueError("validated snapshot must have a payload reference and checksum")
    try:
        encoded = Path(snapshot.payload_ref).read_bytes()
    except OSError as exc:
        raise ValueError("validated snapshot payload is unavailable") from exc
    if hashlib.sha256(encoded).hexdigest() != snapshot.content_checksum:
        raise ValueError("validated snapshot payload checksum does not match")
    try:
        envelope = json.loads(
            encoded.decode("utf-8"), parse_constant=_reject_json_constant
        )
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("validated snapshot payload is not valid UTF-8 JSON") from exc
    if not isinstance(envelope, dict):
        raise ValueError("snapshot envelope must be an object")
    if envelope.get("snapshot_schema") != snapshot.schema_version:
        raise ValueError("snapshot payload schema does not match its record")
    if envelope.get("snapshot_id") not in (None, snapshot.id):
        raise ValueError("snapshot payload id does not match its record")
    if envelope.get("video_id") not in (None, snapshot.video_id):
        raise ValueError("snapshot payload video does not match its record")
    source = envelope.get("source")
    if not isinstance(source, dict) or source.get(
        "content_fingerprint"
    ) != snapshot.source_fingerprint:
        raise ValueError("snapshot payload fingerprint does not match its record")
    analysis = envelope.get("analysis")
    if not isinstance(analysis, dict):
        raise ValueError("snapshot analysis metadata must be an object")
    if (
        analysis.get("pipeline_version") != snapshot.pipeline_version
        or analysis.get("snapshot_id") not in (None, snapshot.id)
        or analysis.get("video_id") not in (None, snapshot.video_id)
    ):
        raise ValueError("snapshot analysis metadata does not match its record")
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        raise ValueError("snapshot payload data must be an object")
    return payload


def _event_candidate(value: Any) -> EventCandidate:
    if not isinstance(value, Mapping):
        raise ValueError("event timeline candidates must be objects")
    try:
        observations = tuple(
            EventObservation.from_dict(item) for item in value["observations"]
        )
        gaps = tuple(
            EventGap(
                start_seconds=item["start_seconds"],
                end_seconds=item["end_seconds"],
                kind=item["kind"],
                observations=tuple(
                    EventObservation.from_dict(observation)
                    for observation in item["observations"]
                ),
            )
            for item in value["gaps"]
        )
        return EventCandidate(
            event_type=value["event_type"],
            source=value["source"],
            observations=observations,
            gaps=gaps,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("snapshot contains an invalid event timeline candidate") from exc


class MomentService:
    """Coordinate moment lifecycle operations over a shared library connection.

    Matching an incoming candidate to an existing identity is deliberately not
    guessed here. The caller must supply an already-resolved moment_id to
    reconcile(); ambiguous matches must remain separate candidates for review.
    """

    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection
        self.repository = MomentRepository(connection)

    def create_candidate(self, **candidate: Any) -> Moment:
        return self.repository.create(**candidate)


    def generate_from_snapshot(
        self,
        snapshot_id: str,
        *,
        category_map: Mapping[str, str | Sequence[str]],
        actor: str = "system",
    ) -> SnapshotGenerationResult:
        """Generate idempotent pending-review moments from one validated snapshot.

        A stable identity is used only for retries of this exact snapshot and
        event interval. No cross-snapshot or semantic matching is attempted.
        """
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("actor must be a non-empty string")
        snapshot = AnalysisSnapshotRepository(self.connection).get(snapshot_id)
        if snapshot is None:
            raise KeyError("Unknown analysis snapshot: " + snapshot_id)
        payload = _read_validated_snapshot(snapshot)
        timeline = payload.get("event_timeline")
        if timeline is None:
            generation = GenerationResult(
                (), (("event_timeline", "missing_event_timeline",
                      "Snapshot does not contain an event timeline."),)
            )
        else:
            if not isinstance(timeline, Mapping) or timeline.get(
                "schema"
            ) != "mototurismo-event-timeline/1":
                raise ValueError("snapshot event timeline schema is invalid")
            raw_candidates = timeline.get("candidates")
            if not isinstance(raw_candidates, list):
                raise ValueError("snapshot event timeline candidates must be a list")
            candidates = tuple(_event_candidate(item) for item in raw_candidates)
            contextual_evidence = timeline.get("contextual_evidence", ())
            if not isinstance(contextual_evidence, list):
                raise ValueError("snapshot contextual evidence must be a list")
            generation = generate_moment_proposals(
                candidates,
                temporal_scope=snapshot.temporal_scope,
                category_map=category_map,
                contextual_evidence=contextual_evidence,
            )

        created = []
        existing_ids = []
        for index, proposal in enumerate(generation.proposals):
            identity = "\\0".join((
                snapshot.id, str(index), proposal.event_type, proposal.source,
                str(proposal.observed_start_seconds),
                str(proposal.observed_end_seconds),
            ))
            moment_id = str(uuid.uuid5(_GENERATED_MOMENT_NAMESPACE, identity))
            existing = self.get(moment_id)
            if existing is not None:
                if existing.video_id != snapshot.video_id:
                    raise RuntimeError("Generated moment identity belongs to another video")
                existing_ids.append(moment_id)
                continue
            categories = [
                {"category": name, "role": role}
                for name, role in proposal.categories
            ]
            moment = self.create_candidate(
                video_id=snapshot.video_id,
                snapshot_id=snapshot.id,
                observed_start_seconds=proposal.observed_start_seconds,
                observed_end_seconds=proposal.observed_end_seconds,
                suggested_start_seconds=proposal.observed_start_seconds,
                suggested_end_seconds=proposal.observed_end_seconds,
                title=proposal.title,
                categories=categories,
                evidence=list(proposal.evidence),
                confidence_band=proposal.confidence_band,
                actor=actor.strip(),
                moment_id=moment_id,
            )
            created.append(moment)
        return SnapshotGenerationResult(
            snapshot_id=snapshot.id,
            video_id=snapshot.video_id,
            created_moments=tuple(created),
            existing_moment_ids=tuple(existing_ids),
            generation=generation,
        )


    def reconcile_from_snapshot(
        self,
        snapshot_id: str,
        *,
        category_map: Mapping[str, str | Sequence[str]],
        moment_matches: Mapping[int, str],
        actor: str = "system",
    ) -> SnapshotReconciliationResult:
        """Reconcile only caller-confirmed proposal-to-moment identities.

        Proposal indices not present in moment_matches are returned for review;
        this method never guesses identities or merges ambiguous moments.
        """
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("actor must be a non-empty string")
        if not isinstance(moment_matches, Mapping):
            raise ValueError("moment_matches must map proposal indices to moment ids")
        clean_matches: dict[int, str] = {}
        used_moment_ids: set[str] = set()
        for index, moment_id in moment_matches.items():
            if isinstance(index, bool) or not isinstance(index, int) or index < 0:
                raise ValueError("moment match indices must be non-negative integers")
            if not isinstance(moment_id, str) or not moment_id.strip():
                raise ValueError("matched moment ids must be non-empty strings")
            if moment_id in used_moment_ids:
                raise ValueError("each existing moment may match at most one proposal")
            clean_matches[index] = moment_id.strip()
            used_moment_ids.add(moment_id.strip())

        snapshot = AnalysisSnapshotRepository(self.connection).get(snapshot_id)
        if snapshot is None:
            raise KeyError("Unknown analysis snapshot: " + snapshot_id)
        payload = _read_validated_snapshot(snapshot)
        timeline = payload.get("event_timeline")
        if timeline is None:
            generation = GenerationResult(
                (), (("event_timeline", "missing_event_timeline",
                      "Snapshot does not contain an event timeline."),)
            )
        else:
            if not isinstance(timeline, Mapping) or timeline.get(
                "schema"
            ) != "mototurismo-event-timeline/1":
                raise ValueError("snapshot event timeline schema is invalid")
            raw_candidates = timeline.get("candidates")
            if not isinstance(raw_candidates, list):
                raise ValueError("snapshot event timeline candidates must be a list")
            candidates = tuple(_event_candidate(item) for item in raw_candidates)
            contextual_evidence = timeline.get("contextual_evidence", ())
            if not isinstance(contextual_evidence, list):
                raise ValueError("snapshot contextual evidence must be a list")
            generation = generate_moment_proposals(
                candidates,
                temporal_scope=snapshot.temporal_scope,
                category_map=category_map,
                contextual_evidence=contextual_evidence,
            )

        invalid_indices = sorted(set(clean_matches) - set(range(len(generation.proposals))))
        if invalid_indices:
            raise ValueError(
                "moment match indices are outside generated proposals: "
                + ", ".join(str(item) for item in invalid_indices)
            )

        reconciled = []
        unmatched = []
        for index, proposal in enumerate(generation.proposals):
            moment_id = clean_matches.get(index)
            if moment_id is None:
                unmatched.append(index)
                continue
            existing = self.get(moment_id)
            if existing is None:
                raise KeyError("Unknown matched moment: " + moment_id)
            if existing.video_id != snapshot.video_id:
                raise ValueError("matched moment belongs to a different video")
            categories = [
                {"category": name, "role": role}
                for name, role in proposal.categories
            ]
            result = self.repository.reconcile(
                moment_id,
                snapshot_id=snapshot.id,
                observed_start_seconds=proposal.observed_start_seconds,
                observed_end_seconds=proposal.observed_end_seconds,
                suggested_start_seconds=proposal.observed_start_seconds,
                suggested_end_seconds=proposal.observed_end_seconds,
                title=proposal.title,
                categories=categories,
                evidence=list(proposal.evidence),
                confidence_band=proposal.confidence_band,
                actor=actor.strip(),
            )
            reconciled.append(result)

        return SnapshotReconciliationResult(
            snapshot_id=snapshot.id,
            video_id=snapshot.video_id,
            reconciled_moments=tuple(reconciled),
            unmatched_proposal_indices=tuple(unmatched),
            generation=generation,
        )

    def get(self, moment_id: str) -> Moment | None:
        return self.repository.get(moment_id)

    def get_current_version(self, moment_id: str) -> MomentVersion | None:
        return self.repository.get_current_version(moment_id)

    def list_for_video(
        self, video_id: str, *, review_status: str | None = None
    ) -> list[Moment]:
        return self.repository.list_for_video(video_id, review_status=review_status)

    def list_versions(self, moment_id: str) -> list[MomentVersion]:
        return self.repository.list_versions(moment_id)

    def list_evidence(self, version_id: str) -> list[MomentEvidence]:
        return self.repository.list_evidence(version_id)

    def list_categories(self, version_id: str) -> list[MomentCategory]:
        return self.repository.list_categories(version_id)

    def list_history(self, moment_id: str) -> list[MomentRevision]:
        return self.repository.list_history(moment_id)

    def revise(
        self, moment_id: str, *, actor: str,
        start_seconds: float | None = None,
        end_seconds: float | None = None,
        title: str | None = None,
        categories: Sequence[Mapping[str, str]] | None = None,
    ) -> Moment:
        return self.repository.revise(
            moment_id, actor=actor, start_seconds=start_seconds,
            end_seconds=end_seconds, title=title, categories=categories,
        )

    def approve(self, moment_id: str, *, actor: str) -> Moment:
        return self.repository.set_review_status(moment_id, "approved", actor=actor)

    def reject(self, moment_id: str, *, actor: str) -> Moment:
        return self.repository.set_review_status(moment_id, "rejected", actor=actor)

    def reopen(self, moment_id: str, *, actor: str) -> Moment:
        return self.repository.set_review_status(moment_id, "pending_review", actor=actor)

    def reconcile(self, moment_id: str, **analysis: Any) -> Moment:
        return self.repository.reconcile(moment_id, **analysis)
