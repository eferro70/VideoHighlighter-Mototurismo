"""Application service for reviewing and reconciling Mototurismo moments."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from modules.mototurismo.library.moment_entities import (
    Moment, MomentCategory, MomentEvidence, MomentRevision, MomentVersion,
)
from modules.mototurismo.library.entities import AnalysisSnapshot
from modules.mototurismo.library.database import transaction, utc_now
from modules.mototurismo.library.repositories.analysis_snapshots import AnalysisSnapshotRepository
from modules.mototurismo.library.repositories.moments import MomentRepository
from modules.media.event_timeline import (
    MAX_EVENT_GAP_SECONDS,
    EventCandidate,
    EventGap,
    EventObservation,
)
from modules.mototurismo.moments.candidate_generator import (
    GenerationResult, MomentProposal, generate_moment_proposals,
)



_GENERATED_MOMENT_NAMESPACE = uuid.UUID("f04e37a2-cb86-4c99-ae77-7d3a02d019bc")
_MIN_INTERVAL_OVERLAP = 0.5


@dataclass(frozen=True)
class _ProposalMatch:
    status: Literal["found", "not_found", "ambiguous"]
    moment_id: str | None = None
    compatible_moment_ids: tuple[str, ...] = ()


class ProposalResolutionConflict(ValueError):
    """A manual proposal resolution conflicts with an existing association."""

    def __init__(
        self,
        message: str,
        *,
        unavailable_moment_ids: Sequence[str] = (),
    ) -> None:
        super().__init__(message)
        self.unavailable_moment_ids = tuple(sorted(set(unavailable_moment_ids)))


def _proposal_key(index: int, proposal: MomentProposal) -> str:
    identity = json.dumps(
        [
            index,
            proposal.event_type,
            proposal.source,
            proposal.observed_start_seconds,
            proposal.observed_end_seconds,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(identity).hexdigest()


def _interval_overlap(
    first_start: float, first_end: float, second_start: float, second_end: float
) -> float:
    intersection = max(0.0, min(first_end, second_end) - max(first_start, second_start))
    union = max(first_end, second_end) - min(first_start, second_start)
    return intersection / union if union > 0 else 0.0


def _proposal_matches_version(
    proposal: MomentProposal,
    version: MomentVersion,
    evidence: Sequence[MomentEvidence],
    *,
    max_gap_seconds: float,
) -> str:
    """Compare event identity using type, source, ordered sightings, and time.

    A match needs at least 50% interval intersection-over-union, matching first
    and last positive sightings, and two order-preserving evidence pairs of the
    same event type and source. The timeline's configured grouping gap caps
    timestamp drift; inadequate evidence within an overlapping interval is
    inconclusive and must not silently become a new identity.
    """
    overlap = _interval_overlap(
        proposal.observed_start_seconds,
        proposal.observed_end_seconds,
        version.observed_start_seconds,
        version.observed_end_seconds,
    )
    if overlap < _MIN_INTERVAL_OVERLAP:
        return "none"

    incoming = sorted(
        item["timestamp_seconds"]
        for item in proposal.evidence
        if item.get("event_type") == proposal.event_type
        and item.get("source") == proposal.source
        and item.get("state") == "present"
    )
    existing = sorted(
        item.timestamp_seconds
        for item in evidence
        if item.event_type == proposal.event_type
        and item.source == proposal.source
        and item.state == "present"
    )
    if not incoming or not existing:
        return "possible"

    if (
        abs(incoming[0] - existing[0]) > max_gap_seconds
        or abs(incoming[-1] - existing[-1]) > max_gap_seconds
    ):
        return "possible"

    # Longest monotonic matching prevents observations from matching out of
    # sequence when nearby events have similar labels and intervals.
    matches = [[0] * (len(existing) + 1) for _ in range(len(incoming) + 1)]
    for incoming_index, incoming_time in enumerate(incoming, start=1):
        for existing_index, existing_time in enumerate(existing, start=1):
            if abs(incoming_time - existing_time) <= max_gap_seconds:
                matches[incoming_index][existing_index] = (
                    matches[incoming_index - 1][existing_index - 1] + 1
                )
            else:
                matches[incoming_index][existing_index] = max(
                    matches[incoming_index - 1][existing_index],
                    matches[incoming_index][existing_index - 1],
                )
    matched_count = matches[-1][-1]
    if matched_count < 2:
        return "possible"
    if matched_count / max(len(incoming), len(existing)) < 0.8:
        return "possible"
    return "match"


def _proposal_json(proposal: MomentProposal) -> str:
    return json.dumps(
        {
            "event_type": proposal.event_type,
            "source": proposal.source,
            "observed_start_seconds": proposal.observed_start_seconds,
            "observed_end_seconds": proposal.observed_end_seconds,
            "title": proposal.title,
            "categories": [
                {"category": category, "role": role}
                for category, role in proposal.categories
            ],
            "evidence": list(proposal.evidence),
            "confidence_band": proposal.confidence_band,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


@dataclass(frozen=True)
class SnapshotGenerationResult:
    """Persisted proposals plus candidates already generated for this snapshot."""

    snapshot_id: str
    video_id: str
    created_moments: tuple[Moment, ...]
    existing_moment_ids: tuple[str, ...]
    generation: GenerationResult
    pending_resolution_keys: tuple[str, ...] = ()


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
    """Coordinate moment lifecycle operations over a shared library connection."""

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
        """Generate or reconcile candidates from one validated snapshot."""
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("actor must be a non-empty string")
        snapshot = AnalysisSnapshotRepository(self.connection).get(snapshot_id)
        if snapshot is None:
            raise KeyError("Unknown analysis snapshot: " + snapshot_id)
        payload = _read_validated_snapshot(snapshot)
        timeline = payload.get("event_timeline")
        max_gap_seconds = None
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
            if "max_gap_seconds" in timeline:
                raw_max_gap = timeline["max_gap_seconds"]
                if (
                    isinstance(raw_max_gap, bool)
                    or not isinstance(raw_max_gap, (int, float))
                ):
                    raise ValueError(
                        "snapshot event timeline max_gap_seconds must be numeric, "
                        "finite, greater than 0, and no more than "
                        f"{MAX_EVENT_GAP_SECONDS:g}"
                    )
                try:
                    max_gap_seconds = float(raw_max_gap)
                except (OverflowError, ValueError) as exc:
                    raise ValueError(
                        "snapshot event timeline max_gap_seconds is invalid"
                    ) from exc
                if (
                    not math.isfinite(max_gap_seconds)
                    or max_gap_seconds <= 0
                    or max_gap_seconds > MAX_EVENT_GAP_SECONDS
                ):
                    raise ValueError(
                        "snapshot event timeline max_gap_seconds must be numeric, "
                        "finite, greater than 0, and no more than "
                        f"{MAX_EVENT_GAP_SECONDS:g}"
                    )
            raw_candidates = timeline.get("candidates")
            if not isinstance(raw_candidates, list):
                raise ValueError("snapshot event timeline candidates must be a list")
            candidates = tuple(_event_candidate(item) for item in raw_candidates)
            contextual_evidence = timeline.get("contextual_evidence", [])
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
        pending_resolution_keys = []
        ambiguous_withheld = []
        for index, proposal in enumerate(generation.proposals):
            identity = "\\0".join((
                snapshot.id, str(index), proposal.event_type, proposal.source,
                str(proposal.observed_start_seconds),
                str(proposal.observed_end_seconds),
            ))
            moment_id = str(uuid.uuid5(_GENERATED_MOMENT_NAMESPACE, identity))
            proposal_key = _proposal_key(index, proposal)
            categories = [
                {"category": name, "role": role}
                for name, role in proposal.categories
            ]
            with transaction(self.connection, "IMMEDIATE"):
                resolution = self.connection.execute(
                    """
                    SELECT decision, moment_id
                    FROM moment_proposal_resolutions
                    WHERE snapshot_id = ? AND proposal_key = ?
                    """,
                    (snapshot.id, proposal_key),
                ).fetchone()
                if resolution is not None:
                    if resolution["decision"] == "associated":
                        existing = self.get(resolution["moment_id"])
                        if existing is None or existing.video_id != snapshot.video_id:
                            raise RuntimeError(
                                "Resolved proposal moment is missing or belongs "
                                "to another video"
                            )
                        existing_ids.append(existing.id)
                    continue

                pending = self.connection.execute(
                    """
                    SELECT matching_status FROM pending_moment_proposals
                    WHERE snapshot_id = ? AND proposal_key = ?
                    """,
                    (snapshot.id, proposal_key),
                ).fetchone()
                if pending is not None:
                    pending_resolution_keys.append(proposal_key)
                    if pending["matching_status"] == "historical_tolerance_missing":
                        ambiguous_withheld.append((
                            proposal_key,
                            "missing_historical_tolerance",
                            "Automatic association remains suspended because the "
                            "snapshot does not record its historical event grouping "
                            "tolerance.",
                        ))
                        continue
                    ambiguous_withheld.append((
                        proposal_key,
                        "ambiguous_moment_match",
                        "Proposal remains pending because its possible moment identity "
                        "requires human resolution.",
                    ))
                    continue

                mapped = self.connection.execute(
                    """
                    SELECT moment_id, video_id
                    FROM moment_proposal_matches
                    WHERE snapshot_id = ? AND proposal_key = ?
                    """,
                    (snapshot.id, proposal_key),
                ).fetchone()
                if mapped is not None:
                    if mapped["video_id"] != snapshot.video_id:
                        raise RuntimeError(
                            "Proposal identity belongs to another video"
                        )
                    existing = self.get(mapped["moment_id"])
                    if existing is None or existing.video_id != snapshot.video_id:
                        raise RuntimeError(
                            "Mapped proposal moment is missing or belongs to another video"
                        )
                    existing_ids.append(existing.id)
                    continue

                assigned = {
                    row["moment_id"]
                    for row in self.connection.execute(
                        """
                        SELECT moment_id FROM moment_proposal_matches
                        WHERE snapshot_id = ?
                        """,
                        (snapshot.id,),
                    ).fetchall()
                }

                exact = self.get(moment_id)
                if exact is not None:
                    source_version = next(
                        (
                            item for item in self.repository.list_versions(moment_id)
                            if item.snapshot_id == snapshot.id
                            and item.observed_start_seconds
                            == proposal.observed_start_seconds
                            and item.observed_end_seconds
                            == proposal.observed_end_seconds
                        ),
                        None,
                    )
                    if exact.video_id != snapshot.video_id or source_version is None:
                        raise RuntimeError(
                            "Generated moment identity collides with another candidate"
                        )
                    result_moment = exact
                    was_created = False
                else:
                    if max_gap_seconds is None:
                        self.connection.execute(
                            """
                            INSERT INTO pending_moment_proposals(
                                snapshot_id, video_id, proposal_key, proposal_json,
                                compatible_moment_ids_json, matching_status, created_at
                            ) VALUES (?, ?, ?, ?, '[]', ?, ?)
                            """,
                            (
                                snapshot.id,
                                snapshot.video_id,
                                proposal_key,
                                _proposal_json(proposal),
                                "historical_tolerance_missing",
                                utc_now(),
                            ),
                        )
                        pending_resolution_keys.append(proposal_key)
                        ambiguous_withheld.append((
                            proposal_key,
                            "missing_historical_tolerance",
                            "Automatic association was suspended because the snapshot "
                            "does not record its historical event grouping tolerance.",
                        ))
                        continue
                    matching = self._find_equivalent_moment(
                        snapshot.video_id,
                        proposal,
                        excluded=assigned,
                        max_gap_seconds=max_gap_seconds,
                    )
                    if matching.status == "ambiguous":
                        self.connection.execute(
                            """
                            INSERT INTO pending_moment_proposals(
                                snapshot_id, video_id, proposal_key, proposal_json,
                                compatible_moment_ids_json, matching_status, created_at
                            ) VALUES (?, ?, ?, ?, ?, 'candidates_known', ?)
                            """,
                            (
                                snapshot.id,
                                snapshot.video_id,
                                proposal_key,
                                _proposal_json(proposal),
                                json.dumps(
                                    matching.compatible_moment_ids,
                                    separators=(",", ":"),
                                ),
                                utc_now(),
                            ),
                        )
                        pending_resolution_keys.append(proposal_key)
                        ambiguous_withheld.append((
                            proposal_key,
                            "ambiguous_moment_match",
                            "More than one or an inconclusive existing moment could "
                            "represent this proposal; human resolution is required.",
                        ))
                        continue
                    if matching.status == "not_found":
                        result_moment = self.repository.create(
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
                            _transactional=False,
                        )
                        was_created = True
                    elif matching.status == "found":
                        result_moment = self.repository.reconcile(
                            matching.moment_id,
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
                            _transactional=False,
                        )
                        was_created = False
                    else:
                        raise RuntimeError(
                            "Moment matcher returned an invalid result state"
                        )

                self.connection.execute(
                    """
                    INSERT INTO moment_proposal_matches(
                        snapshot_id, video_id, proposal_key, moment_id, matched_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot.id,
                        snapshot.video_id,
                        proposal_key,
                        result_moment.id,
                        utc_now(),
                    ),
                )
                if was_created:
                    created.append(result_moment)
                else:
                    existing_ids.append(result_moment.id)
        return SnapshotGenerationResult(
            snapshot_id=snapshot.id,
            video_id=snapshot.video_id,
            created_moments=tuple(created),
            existing_moment_ids=tuple(existing_ids),
            generation=GenerationResult(
                generation.proposals,
                generation.withheld + tuple(ambiguous_withheld),
            ),
            pending_resolution_keys=tuple(pending_resolution_keys),
        )

    def list_pending_proposals(self, *, video_id: str | None = None) -> list[dict]:
        sql = """
            SELECT proposal.snapshot_id, proposal.video_id, proposal.proposal_key,
                   proposal.proposal_json, proposal.compatible_moment_ids_json,
                   proposal.matching_status, proposal.created_at
            FROM pending_moment_proposals AS proposal
            LEFT JOIN moment_proposal_resolutions AS resolution
              ON resolution.snapshot_id = proposal.snapshot_id
             AND resolution.proposal_key = proposal.proposal_key
            WHERE resolution.snapshot_id IS NULL
        """
        parameters: tuple[str, ...] = ()
        if video_id is not None:
            if not isinstance(video_id, str) or not video_id.strip():
                raise ValueError("video_id must be a non-empty string")
            sql += " AND proposal.video_id = ?"
            parameters = (video_id.strip(),)
        sql += " ORDER BY proposal.created_at, proposal.snapshot_id, proposal.proposal_key"
        result = []
        for row in self.connection.execute(sql, parameters).fetchall():
            item = dict(row)
            item["proposal"] = json.loads(item.pop("proposal_json"))
            item["compatible_moment_ids"] = json.loads(
                item.pop("compatible_moment_ids_json")
            )
            item["unavailable_moment_ids"] = [
                used["moment_id"]
                for used in self.connection.execute(
                    """
                    SELECT moment_id FROM moment_proposal_matches
                    WHERE snapshot_id = ? AND proposal_key != ?
                    """,
                    (item["snapshot_id"], item["proposal_key"]),
                ).fetchall()
            ]
            result.append(item)
        return result

    def resolve_pending_proposal(
        self,
        snapshot_id: str,
        proposal_key: str,
        *,
        decision: Literal["approve", "reject", "associate", "discard"],
        actor: str,
        moment_id: str | None = None,
        start_seconds: float | None = None,
        end_seconds: float | None = None,
        title: str | None = None,
        categories: Sequence[Mapping[str, str]] | None = None,
    ) -> dict:
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("actor must be a non-empty string")
        if decision not in {"approve", "reject", "associate", "discard"}:
            raise ValueError(
                "decision must be 'approve', 'reject', or 'associate'"
            )
        action = "reject" if decision == "discard" else decision
        if decision in {"approve", "associate"} and moment_id is not None:
            if not isinstance(moment_id, str) or not moment_id.strip():
                raise ValueError("moment_id must be a non-empty string")
            moment_id = moment_id.strip()
        elif decision == "associate":
            if not isinstance(moment_id, str) or not moment_id.strip():
                raise ValueError("moment_id is required when associating a proposal")
            moment_id = moment_id.strip()
        elif moment_id is not None:
            raise ValueError("moment_id is only valid when associating a proposal")
        if (start_seconds is None) != (end_seconds is None):
            raise ValueError("start_seconds and end_seconds must be provided together")

        with transaction(self.connection, "IMMEDIATE"):
            pending = self.connection.execute(
                """
                SELECT * FROM pending_moment_proposals
                WHERE snapshot_id = ? AND proposal_key = ?
                """,
                (snapshot_id, proposal_key),
            ).fetchone()
            if pending is None:
                raise KeyError("Unknown pending moment proposal")
            proposal_data = json.loads(pending["proposal_json"])
            resolution_moment_id = moment_id
            if action == "approve" and moment_id is None:
                resolution_moment_id = str(uuid.uuid5(
                    _GENERATED_MOMENT_NAMESPACE,
                    f"{snapshot_id}\\0{proposal_key}\\0manual-approval",
                ))
            prior = self.connection.execute(
                """
                SELECT * FROM moment_proposal_resolutions
                WHERE snapshot_id = ? AND proposal_key = ?
                """,
                (snapshot_id, proposal_key),
            ).fetchone()
            stored_decision = (
                "associated" if action in {"approve", "associate"} else "discarded"
            )
            if prior is not None:
                prior_action = (
                    prior["resolution_action"]
                    if "resolution_action" in prior.keys()
                    else None
                )
                prior_unavailable = (
                    (prior["moment_id"],) if prior["moment_id"] else ()
                )
                if (
                    prior["decision"] != stored_decision
                    or prior["moment_id"] != resolution_moment_id
                ):
                    raise ProposalResolutionConflict(
                        "Pending proposal was already resolved differently",
                        unavailable_moment_ids=prior_unavailable,
                    )
                if stored_decision == "associated":
                    if prior_action is None:
                        raise ProposalResolutionConflict(
                            "Pending proposal was already resolved before the "
                            "original action was recorded; cannot confirm "
                            f"compatibility with '{action}'",
                            unavailable_moment_ids=prior_unavailable,
                        )
                    if prior_action != action:
                        raise ProposalResolutionConflict(
                            f"Pending proposal was already resolved with action "
                            f"'{prior_action}', not '{action}'",
                            unavailable_moment_ids=prior_unavailable,
                        )
                return dict(prior)

            if action in {"approve", "associate"}:
                candidates = json.loads(pending["compatible_moment_ids_json"])
                is_legacy_missing_tolerance = (
                    pending["matching_status"] == "historical_tolerance_missing"
                )
                if moment_id is not None:
                    if candidates and moment_id not in candidates:
                        raise ValueError(
                            "moment_id must be one of the recorded compatible candidates"
                        )
                    if not candidates and not is_legacy_missing_tolerance:
                        raise ValueError(
                            "proposal has no candidates available for manual association"
                        )
                    moment = self.get(moment_id)
                    if moment is None:
                        raise KeyError("Unknown moment: " + moment_id)
                    if moment.video_id != pending["video_id"]:
                        raise ValueError("moment belongs to a different video")
                    if action == "approve" and moment.review_status == "rejected":
                        raise ValueError(
                            "Rejected moments can only be explicitly reopened"
                        )
                    already_assigned = self.connection.execute(
                        """
                        SELECT moment_id FROM moment_proposal_matches
                        WHERE snapshot_id = ? AND proposal_key != ?
                        """,
                        (snapshot_id, proposal_key),
                    ).fetchall()
                    unavailable = {row["moment_id"] for row in already_assigned}
                    if moment_id in unavailable:
                        raise ProposalResolutionConflict(
                            "moment is already associated with another proposal "
                            "from this snapshot",
                            unavailable_moment_ids=unavailable,
                        )
                elif action == "associate":
                    raise ValueError(
                        "moment_id is required when associating a proposal"
                    )

                observed_start = proposal_data["observed_start_seconds"]
                observed_end = proposal_data["observed_end_seconds"]
                suggested_start = (
                    observed_start if start_seconds is None else start_seconds
                )
                suggested_end = observed_end if end_seconds is None else end_seconds
                resolved_title = proposal_data["title"] if title is None else title
                resolved_categories = (
                    [
                        {"category": item["category"], "role": item["role"]}
                        for item in proposal_data["categories"]
                    ]
                    if categories is None else categories
                )
                resolved_categories = self.repository._normalise_categories(
                    resolved_categories
                )
                proposal = MomentProposal(
                    event_type=proposal_data["event_type"],
                    source=proposal_data["source"],
                    observed_start_seconds=observed_start,
                    observed_end_seconds=observed_end,
                    title=resolved_title,
                    categories=tuple(
                        (item["category"], item["role"])
                        for item in resolved_categories
                    ),
                    evidence=tuple(proposal_data["evidence"]),
                    confidence_band=proposal_data["confidence_band"],
                )
                if action == "approve" and moment_id is None:
                    moment = self.repository.create(
                        video_id=pending["video_id"],
                        snapshot_id=snapshot_id,
                        observed_start_seconds=observed_start,
                        observed_end_seconds=observed_end,
                        suggested_start_seconds=suggested_start,
                        suggested_end_seconds=suggested_end,
                        title=proposal.title,
                        categories=resolved_categories,
                        evidence=list(proposal.evidence),
                        confidence_band=proposal.confidence_band,
                        actor=actor.strip(),
                        moment_id=resolution_moment_id,
                        _transactional=False,
                    )
                    self.repository.set_review_status(
                        moment.id, "approved", actor=actor.strip(),
                        _transactional=False,
                    )
                else:
                    self.repository.reconcile(
                        resolution_moment_id,
                        snapshot_id=snapshot_id,
                        observed_start_seconds=observed_start,
                        observed_end_seconds=observed_end,
                        suggested_start_seconds=suggested_start,
                        suggested_end_seconds=suggested_end,
                        title=proposal.title,
                        categories=resolved_categories,
                        evidence=list(proposal.evidence),
                        confidence_band=proposal.confidence_band,
                        actor=actor.strip(),
                        _transactional=False,
                    )
                    if action == "approve":
                        self.repository.set_review_status(
                            resolution_moment_id, "approved", actor=actor.strip(),
                            _transactional=False,
                        )
                self.connection.execute(
                    """
                    INSERT INTO moment_proposal_matches(
                        snapshot_id, video_id, proposal_key, moment_id, matched_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        pending["video_id"],
                        proposal_key,
                        resolution_moment_id,
                        utc_now(),
                    ),
                )

            now = utc_now()
            self.connection.execute(
                """
                INSERT INTO moment_proposal_resolutions(
                    snapshot_id, video_id, proposal_key, decision,
                    resolution_action, moment_id, actor, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    pending["video_id"],
                    proposal_key,
                    stored_decision,
                    action,
                    resolution_moment_id,
                    actor.strip(),
                    now,
                ),
            )
            return {
                "snapshot_id": snapshot_id,
                "video_id": pending["video_id"],
                "proposal_key": proposal_key,
                "decision": stored_decision,
                "resolution_action": action,
                "moment_id": resolution_moment_id,
                "actor": actor.strip(),
                "resolved_at": now,
            }

    def _find_equivalent_moment(
        self,
        video_id: str,
        proposal: MomentProposal,
        *,
        excluded: set[str],
        max_gap_seconds: float | None,
    ) -> _ProposalMatch:
        if max_gap_seconds is None or max_gap_seconds <= 0:
            raise ValueError("max_gap_seconds is required for proposal matching")
        matches: set[str] = set()
        possible: set[str] = set()
        for moment in self.repository.list_for_video(video_id):
            if moment.id in excluded:
                continue
            for version in self.repository.list_versions(moment.id):
                version_match = _proposal_matches_version(
                    proposal,
                    version,
                    self.repository.list_evidence(version.id),
                    max_gap_seconds=max_gap_seconds,
                )
                if version_match == "match":
                    matches.add(moment.id)
                    break
                if version_match == "possible":
                    possible.add(moment.id)
        candidates = tuple(sorted(matches | possible))
        if len(matches) == 1 and not (possible - matches):
            return _ProposalMatch("found", next(iter(matches)), candidates)
        if candidates:
            return _ProposalMatch("ambiguous", compatible_moment_ids=candidates)
        return _ProposalMatch("not_found")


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
            contextual_evidence = timeline.get("contextual_evidence", [])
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
