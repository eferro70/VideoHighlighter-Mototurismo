from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from threading import Barrier
from itertools import combinations_with_replacement

import pytest
from fastapi import HTTPException

from modules.media.coverage_evidence import CoverageEvidence
from modules.media.event_timeline import EventObservation, group_event_observations
from modules.mototurismo.analysis import worker_persistence
from modules.mototurismo.analysis.coverage_recorder import CoverageEvidenceRecorder
from modules.mototurismo.analysis.snapshot_service import (
    SnapshotResult,
    persist_cached_analysis,
)
from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.moment_entities import MomentEvidence, MomentVersion
from modules.mototurismo.library.repositories.analysis_snapshots import (
    AnalysisSnapshotRepository,
)
from modules.mototurismo.library.repositories.coverage_evidence import (
    CoverageEvidenceRepository,
)
from modules.mototurismo.library.repositories.moments import MomentRepository
from modules.mototurismo.moments.category_map import EVENT_CATEGORY_MAP
from modules.mototurismo.moments.candidate_generator import MomentProposal
from modules.mototurismo.moments.service import MomentService, _proposal_matches_version
import sidecar.server as sidecar_server


_VIDEO_COVERAGE_METADATA = {
    "video": {
        "method": "synthetic_test_decoder",
        "measured": True,
        "frame_rate_mode": "unknown",
        "boundary_resolution_seconds": 0.1,
        "first_pts_seconds": 0.0,
        "last_pts_seconds": 9.9,
    }
}
_OMIT_MAX_GAP = object()


class _Cache:
    def __init__(self, data):
        self.data = deepcopy(data)

    def load(self, _video_path, params=None):
        return deepcopy(self.data)


def _analysis(
    event_type, timestamps=(2.0, 4.0), timeline_max_gap=3.0
):
    event_types = (event_type,) if isinstance(event_type, str) else tuple(event_type)
    observations = tuple(
        EventObservation(
            name, timestamp, "present", "synthetic_detector",
            max(0.1, 0.9 - index * 0.1),
        )
        for name in event_types
        for index, timestamp in enumerate(timestamps)
    )
    candidates = group_event_observations(observations, max_gap_seconds=3.0)
    return {
        "cache_complete": True,
        "pipeline_version": "synthetic-test",
        "analysis_signature": f"synthetic-{event_types}",
        "analysis_parameters": {},
        "video_metadata": {"duration": 10.0, "fps": 30.0},
        "transcript": {
            "segments": [],
            "language": "pt",
            "cached_full_transcript": True,
        },
        "objects": [],
        "actions": [],
        "actions_all": [],
        "scenes": [],
        "motion_events": [],
        "motion_peaks": [],
        "audio": {},
        "event_timeline": {
            "schema": "mototurismo-event-timeline/1",
            "observations": [item.to_dict() for item in observations],
            "candidates": [item.to_dict() for item in candidates],
            **({} if timeline_max_gap is _OMIT_MAX_GAP else {
                "max_gap_seconds": timeline_max_gap,
            }),
        },
    }


def _persist(
    connection,
    tmp_path,
    video_path,
    event_type,
    *,
    category_map=None,
    timestamps=(2.0, 4.0),
    timeline_max_gap=3.0,
):
    video_path.write_bytes(f"synthetic:{event_type}".encode())
    run_id = f"synthetic-run-{event_type}-{timestamps[0]}-{timestamps[1]}"
    CoverageEvidenceRepository(connection).add(
        run_id,
        video_path,
        CoverageEvidence(
            stream="video",
            start_seconds=0.0,
            end_seconds=10.0,
            producer="video_decoder",
            evidence_type="decoded_chunk",
            evidence_id=run_id,
        ),
    )
    return persist_cached_analysis(
        connection,
        _Cache(_analysis(event_type, timestamps, timeline_max_gap)),
        video_path,
        payload_dir=tmp_path / "snapshots",
        coverage_run_id=run_id,
        coverage_stream_metadata=_VIDEO_COVERAGE_METADATA,
        category_map=category_map,
    )


@pytest.fixture
def connection(tmp_path):
    database = connect_database(tmp_path / "library.sqlite3")
    try:
        yield database
    finally:
        database.close()


def test_persisted_snapshot_generates_library_moment_with_source_evidence(
    connection, tmp_path
):
    result = _persist(
        connection,
        tmp_path,
        tmp_path / "video-one.mp4",
        "custom_event",
        category_map={"custom_event": ["user-category"]},
    )

    assert result.generated_moment_count == 1
    assert result.moment_generation_error is None
    snapshot = AnalysisSnapshotRepository(connection).get(result.snapshot_id)
    assert snapshot is not None
    assert snapshot.status == "completed"
    assert snapshot.validation_state == "validated"

    service = MomentService(connection)
    moments = service.list_for_video(result.video_id)
    assert len(moments) == 1
    moment = moments[0]
    assert moment.review_status == "pending_review"
    version = service.get_current_version(moment.id)
    assert version.snapshot_id == result.snapshot_id
    assert (version.current_start_seconds, version.current_end_seconds) == (2.0, 4.0)
    assert [item.category for item in service.list_categories(version.id)] == [
        "user-category"
    ]
    evidence = service.list_evidence(version.id)
    assert [item.source for item in evidence] == [
        "synthetic_detector", "synthetic_detector"
    ]
    assert [item.snapshot_id for item in evidence] == [
        result.snapshot_id, result.snapshot_id
    ]


def test_generation_reprocessing_same_snapshot_does_not_duplicate_moment(
    connection, tmp_path
):
    result = _persist(
        connection,
        tmp_path,
        tmp_path / "video-one.mp4",
        "custom_event",
        category_map={"custom_event": "user-category"},
    )
    service = MomentService(connection)

    repeated = service.generate_from_snapshot(
        result.snapshot_id,
        category_map={"custom_event": "user-category"},
    )

    assert repeated.created_moments == ()
    assert len(repeated.existing_moment_ids) == 1
    assert len(service.list_for_video(result.video_id)) == 1


def test_same_event_in_different_snapshots_reuses_moment_and_preserves_history(
    connection, tmp_path
):
    video_path = tmp_path / "same-event.mp4"
    first = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.0, 4.0),
    )
    second = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.5, 4.5),
    )

    service = MomentService(connection)
    moments = service.list_for_video(first.video_id)
    assert first.snapshot_id != second.snapshot_id
    assert len(moments) == 1
    versions = service.list_versions(moments[0].id)
    assert len(versions) == 2
    assert {version.snapshot_id for version in versions} == {
        first.snapshot_id, second.snapshot_id
    }
    assert len(service.list_evidence(versions[0].id)) == 2
    assert len(service.list_evidence(versions[1].id)) == 2


def test_same_video_distinct_events_are_not_merged(
    connection, tmp_path
):
    video_path = tmp_path / "distinct-events.mp4"
    first = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.0, 4.0),
    )
    _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(7.0, 9.0),
    )

    service = MomentService(connection)
    moments = service.list_for_video(first.video_id)
    assert len(moments) == 2
    assert {
        (
            service.get_current_version(moment.id).observed_start_seconds,
            service.get_current_version(moment.id).observed_end_seconds,
        )
        for moment in moments
    } == {(2.0, 4.0), (7.0, 9.0)}


def test_distinct_nearby_events_are_not_merged(connection, tmp_path):
    video_path = tmp_path / "nearby-events.mp4"
    first = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.0, 4.0),
    )
    _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(4.5, 6.5),
    )

    service = MomentService(connection)
    moments = service.list_for_video(first.video_id)
    assert len(moments) == 2
    assert {
        (
            service.get_current_version(moment.id).observed_start_seconds,
            service.get_current_version(moment.id).observed_end_seconds,
        )
        for moment in moments
    } == {(2.0, 4.0), (4.5, 6.5)}


def test_close_distinct_events_with_overlapping_intervals_are_ambiguous(
    connection, tmp_path, monkeypatch
):
    video_path = tmp_path / "overlapping-nearby-events.mp4"

    def defer_generation(*_args, **_kwargs):
        raise RuntimeError("defer first snapshot generation")

    with monkeypatch.context() as context:
        context.setattr(MomentService, "generate_from_snapshot", defer_generation)
        first = _persist(
            connection, tmp_path, video_path, "riding motorcycle",
            timestamps=(1.0, 3.0, 5.0),
        )

    service = MomentService(connection)
    first_evidence = [
        {
            "event_type": "riding motorcycle",
            "source": "synthetic_detector",
            "timestamp_seconds": timestamp,
            "state": "present",
            "confidence": 0.9,
        }
        for timestamp in (1.0, 3.0, 5.0)
    ]
    second_evidence = [
        {
            "event_type": "riding motorcycle",
            "source": "synthetic_detector",
            "timestamp_seconds": timestamp,
            "state": "present",
            "confidence": 0.9,
        }
        for timestamp in (2.0, 4.0, 6.0)
    ]
    service.create_candidate(
        video_id=first.video_id,
        snapshot_id=first.snapshot_id,
        observed_start_seconds=1.0,
        observed_end_seconds=5.0,
        suggested_start_seconds=1.0,
        suggested_end_seconds=5.0,
        title="First close synthetic event",
        categories=[{"category": "pilotagem", "role": "primary"}],
        evidence=first_evidence,
        moment_id="overlapping-first-event",
    )
    service.create_candidate(
        video_id=first.video_id,
        snapshot_id=first.snapshot_id,
        observed_start_seconds=2.0,
        observed_end_seconds=6.0,
        suggested_start_seconds=2.0,
        suggested_end_seconds=6.0,
        title="Second close synthetic event",
        categories=[{"category": "pilotagem", "role": "primary"}],
        evidence=second_evidence,
        moment_id="overlapping-second-event",
    )
    second = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(1.5, 3.5, 5.5),
    )

    moments = service.list_for_video(first.video_id)
    assert len(moments) == 2
    assert second.moment_generation_error is None
    assert second.withheld_moments[0][1] == "ambiguous_moment_match"
    assert len(service.list_pending_proposals()) == 1
    assert {
        (
            service.get_current_version(moment.id).observed_start_seconds,
            service.get_current_version(moment.id).observed_end_seconds,
        )
        for moment in moments
    } == {(1.0, 5.0), (2.0, 6.0)}


def _create_ambiguous_proposal(connection, tmp_path, monkeypatch, name):
    video_path = tmp_path / f"{name}.mp4"

    def defer_generation(*_args, **_kwargs):
        raise RuntimeError("defer generation until candidates are prepared")

    with monkeypatch.context() as context:
        context.setattr(MomentService, "generate_from_snapshot", defer_generation)
        first = _persist(
            connection, tmp_path, video_path, "riding motorcycle",
            timestamps=(2.0, 4.0),
        )
        second = _persist(
            connection, tmp_path, video_path, "riding motorcycle",
            timestamps=(2.1, 4.1),
        )

    service = MomentService(connection)
    evidence = [
        {
            "event_type": "riding motorcycle",
            "source": "synthetic_detector",
            "timestamp_seconds": timestamp,
            "state": "present",
            "confidence": 0.9,
        }
        for timestamp in (2.0, 4.0)
    ]
    candidate_ids = (f"{name}-candidate-a", f"{name}-candidate-b")
    for candidate_id in candidate_ids:
        service.create_candidate(
            video_id=first.video_id,
            snapshot_id=first.snapshot_id,
            observed_start_seconds=2.0,
            observed_end_seconds=4.0,
            suggested_start_seconds=2.0,
            suggested_end_seconds=4.0,
            title="Synthetic riding moment",
            categories=[{"category": "pilotagem", "role": "primary"}],
            evidence=evidence,
            moment_id=candidate_id,
        )
    result = service.generate_from_snapshot(
        second.snapshot_id, category_map=EVENT_CATEGORY_MAP
    )
    assert len(result.pending_resolution_keys) == 1
    return first, second, result.pending_resolution_keys[0], candidate_ids


def test_temporal_jitter_between_snapshots_matches_same_event(
    connection, tmp_path
):
    video_path = tmp_path / "jittered-event.mp4"
    first = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.0, 4.0),
    )
    _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.4, 4.4),
    )

    assert len(MomentService(connection).list_for_video(first.video_id)) == 1


def test_proposal_lcs_matches_reference_for_sorted_timestamps():
    def reference_lcs(first, second, tolerance):
        rows = len(first) + 1
        columns = len(second) + 1
        table = [[0] * columns for _ in range(rows)]
        for i in range(1, rows):
            for j in range(1, columns):
                if abs(first[i - 1] - second[j - 1]) <= tolerance:
                    table[i][j] = table[i - 1][j - 1] + 1
                else:
                    table[i][j] = max(table[i - 1][j], table[i][j - 1])
        return table[-1][-1]

    ordered_sequences = [
        sequence
        for length in (2, 3)
        for sequence in combinations_with_replacement(range(4), length)
    ]
    version = MomentVersion(
        id="version-lcs", moment_id="moment-lcs", video_id="video-lcs",
        snapshot_id="snapshot-lcs", version_number=1,
        observed_start_seconds=0, observed_end_seconds=3,
        suggested_start_seconds=0, suggested_end_seconds=3,
        current_start_seconds=0, current_end_seconds=3,
        suggested_title="LCS", current_title="LCS", detector_confidence=None,
        evidence_strength=None, confidence_band="low", created_at="now",
    )
    for incoming in ordered_sequences:
        proposal = MomentProposal(
            event_type="event", source="test", observed_start_seconds=0,
            observed_end_seconds=3, title="LCS", categories=(),
            evidence=tuple({
                "event_type": "event", "source": "test", "state": "present",
                "timestamp_seconds": timestamp,
            } for timestamp in incoming),
        )
        for existing in ordered_sequences:
            evidence = tuple(
                MomentEvidence(
                    id=index, moment_version_id=version.id,
                    snapshot_id=version.snapshot_id, event_type="event",
                    source="test", timestamp_seconds=timestamp,
                    state="present", confidence=None,
                )
                for index, timestamp in enumerate(existing)
            )
            tolerance = 1
            count = reference_lcs(incoming, existing, tolerance)
            expected = (
                "match"
                if count >= 2 and count / max(len(incoming), len(existing)) >= 0.8
                else "possible"
            )
            assert _proposal_matches_version(
                proposal, version, evidence, max_gap_seconds=tolerance
            ) == expected


def test_multiple_compatible_moments_are_retained_as_ambiguous_without_duplication(
    connection, tmp_path, monkeypatch
):
    first, second, proposal_key, candidate_ids = _create_ambiguous_proposal(
        connection, tmp_path, monkeypatch, "ambiguous-events"
    )
    service = MomentService(connection)
    first_attempt = service.generate_from_snapshot(
        second.snapshot_id, category_map=EVENT_CATEGORY_MAP
    )
    second_attempt = service.generate_from_snapshot(
        second.snapshot_id, category_map=EVENT_CATEGORY_MAP
    )
    pending = connection.execute(
        """
        SELECT snapshot_id, video_id, proposal_key, proposal_json,
               compatible_moment_ids_json
        FROM pending_moment_proposals
        """
    ).fetchone()

    assert len(service.list_for_video(first.video_id)) == 2
    assert first_attempt.created_moments == second_attempt.created_moments == ()
    assert first_attempt.pending_resolution_keys == second_attempt.pending_resolution_keys
    assert len(first_attempt.pending_resolution_keys) == 1
    assert first_attempt.pending_resolution_keys == (proposal_key,)
    assert first_attempt.generation.withheld[-1][1] == "ambiguous_moment_match"
    assert pending["snapshot_id"] == second.snapshot_id
    assert pending["video_id"] == first.video_id
    assert json.loads(pending["proposal_json"])["evidence"]
    assert set(json.loads(pending["compatible_moment_ids_json"])) == {
        *candidate_ids
    }
    assert connection.execute(
        "SELECT COUNT(*) FROM pending_moment_proposals"
    ).fetchone()[0] == 1


def test_ambiguous_proposal_can_be_associated_and_stays_resolved(
    connection, tmp_path, monkeypatch
):
    _, snapshot, proposal_key, candidate_ids = _create_ambiguous_proposal(
        connection, tmp_path, monkeypatch, "associate-ambiguous"
    )
    service = MomentService(connection)

    pending = service.list_pending_proposals()
    assert len(pending) == 1
    assert pending[0]["proposal_key"] == proposal_key
    resolution = service.resolve_pending_proposal(
        snapshot.snapshot_id,
        proposal_key,
        decision="associate",
        moment_id=candidate_ids[0],
        actor="synthetic-reviewer",
    )
    repeated = service.resolve_pending_proposal(
        snapshot.snapshot_id,
        proposal_key,
        decision="associate",
        moment_id=candidate_ids[0],
        actor="synthetic-reviewer",
    )

    assert resolution == repeated
    assert resolution["decision"] == "associated"
    assert resolution["actor"] == "synthetic-reviewer"
    assert service.list_pending_proposals() == []
    reprocessed = service.generate_from_snapshot(
        snapshot.snapshot_id, category_map=EVENT_CATEGORY_MAP
    )
    assert reprocessed.created_moments == ()
    assert reprocessed.existing_moment_ids == (candidate_ids[0],)
    assert connection.execute(
        "SELECT COUNT(*) FROM moment_proposal_resolutions"
    ).fetchone()[0] == 1
    assert connection.execute(
        """
        SELECT COUNT(*) FROM moment_revision_history
        WHERE moment_id = ? AND action = 'reanalysis'
        """,
        (candidate_ids[0],),
    ).fetchone()[0] == 1


def test_ambiguous_proposal_can_be_discarded(
    connection, tmp_path, monkeypatch
):
    _, snapshot, proposal_key, candidate_ids = _create_ambiguous_proposal(
        connection, tmp_path, monkeypatch, "discard-ambiguous"
    )
    service = MomentService(connection)

    resolution = service.resolve_pending_proposal(
        snapshot.snapshot_id,
        proposal_key,
        decision="discard",
        actor="synthetic-reviewer",
    )
    repeated = service.resolve_pending_proposal(
        snapshot.snapshot_id,
        proposal_key,
        decision="discard",
        actor="synthetic-reviewer",
    )
    assert resolution == repeated
    assert resolution["decision"] == "discarded"
    assert resolution["moment_id"] is None
    assert service.list_pending_proposals() == []
    result = service.generate_from_snapshot(
        snapshot.snapshot_id, category_map=EVENT_CATEGORY_MAP
    )
    assert result.created_moments == result.existing_moment_ids == ()
    assert result.pending_resolution_keys == ()
    assert connection.execute(
        "SELECT COUNT(*) FROM pending_moment_proposals"
    ).fetchone()[0] == 1
    assert connection.execute(
        "SELECT decision FROM moment_proposal_resolutions"
    ).fetchone()[0] == "discarded"


def test_ambiguous_proposal_rejects_other_video_and_conflicting_decision(
    connection, tmp_path, monkeypatch
):
    _, snapshot, proposal_key, candidate_ids = _create_ambiguous_proposal(
        connection, tmp_path, monkeypatch, "wrong-video-resolution"
    )
    other_video = _persist(
        connection,
        tmp_path,
        tmp_path / "resolution-other-video.mp4",
        "riding motorcycle",
    )
    other_moment = MomentService(connection).list_for_video(other_video.video_id)[0]
    service = MomentService(connection)

    with pytest.raises(ValueError, match="recorded compatible candidates"):
        service.resolve_pending_proposal(
            snapshot.snapshot_id,
            proposal_key,
            decision="associate",
            moment_id=other_moment.id,
            actor="synthetic-reviewer",
        )
    service.resolve_pending_proposal(
        snapshot.snapshot_id,
        proposal_key,
        decision="associate",
        moment_id=candidate_ids[0],
        actor="synthetic-reviewer",
    )
    with pytest.raises(ValueError, match="already resolved differently"):
        service.resolve_pending_proposal(
            snapshot.snapshot_id,
            proposal_key,
            decision="associate",
            moment_id=candidate_ids[1],
            actor="synthetic-reviewer",
        )


def test_concurrent_resolution_is_idempotent(connection, tmp_path, monkeypatch):
    _, snapshot, proposal_key, candidate_ids = _create_ambiguous_proposal(
        connection, tmp_path, monkeypatch, "concurrent-resolution"
    )
    database_path = tmp_path / "library.sqlite3"

    def resolve(_):
        with connect_database(database_path) as worker_connection:
            return MomentService(worker_connection).resolve_pending_proposal(
                snapshot.snapshot_id,
                proposal_key,
                decision="associate",
                moment_id=candidate_ids[0],
                actor="synthetic-reviewer",
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(resolve, range(2)))

    assert results[0] == results[1]
    assert connection.execute(
        "SELECT COUNT(*) FROM moment_proposal_resolutions"
    ).fetchone()[0] == 1
    assert connection.execute(
        """
        SELECT COUNT(*) FROM moment_versions
        WHERE moment_id = ? AND snapshot_id = ?
        """,
        (candidate_ids[0], snapshot.snapshot_id),
    ).fetchone()[0] == 1






@pytest.mark.parametrize(
    "max_gap", [None, 0, -0.1, 5.01, 1000, "not-a-number"]
)
def test_snapshot_generation_rejects_out_of_range_max_gap(
    connection, tmp_path, max_gap
):
    result = _persist(
        connection,
        tmp_path,
        tmp_path / f"invalid-gap-{max_gap}.mp4",
        "riding motorcycle",
        timeline_max_gap=max_gap,
    )
    assert result.snapshot_id
    assert "max_gap_seconds must be numeric, finite, greater than 0, and no more than 5" in (
        result.moment_generation_error
    )


def test_legacy_snapshot_without_max_gap_is_pending_and_manually_associable(
    connection, tmp_path
):
    video_path = tmp_path / "legacy-tolerance-video.mp4"
    first = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.0, 4.0),
    )
    service = MomentService(connection)
    original = service.list_for_video(first.video_id)[0]

    legacy = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.1, 4.1), timeline_max_gap=_OMIT_MAX_GAP,
    )
    pending = service.list_pending_proposals(video_id=first.video_id)

    assert len(service.list_for_video(first.video_id)) == 1
    assert len(pending) == 1
    proposal = pending[0]
    assert proposal["snapshot_id"] == legacy.snapshot_id
    assert proposal["compatible_moment_ids"] == []
    assert proposal["matching_status"] == "historical_tolerance_missing"
    assert legacy.withheld_moments[-1][1] == "missing_historical_tolerance"
    repeated_generation = service.generate_from_snapshot(
        legacy.snapshot_id, category_map=EVENT_CATEGORY_MAP
    )
    assert repeated_generation.generation.withheld[-1][1] == (
        "missing_historical_tolerance"
    )

    first_resolution = service.resolve_pending_proposal(
        legacy.snapshot_id,
        proposal["proposal_key"],
        decision="associate",
        moment_id=original.id,
        actor="legacy-reviewer",
    )
    repeated_resolution = service.resolve_pending_proposal(
        legacy.snapshot_id,
        proposal["proposal_key"],
        decision="associate",
        moment_id=original.id,
        actor="legacy-reviewer",
    )
    assert repeated_resolution == first_resolution
    assert service.list_pending_proposals(video_id=first.video_id) == []
    assert connection.execute(
        "SELECT COUNT(*) FROM moment_proposal_resolutions WHERE snapshot_id = ?",
        (legacy.snapshot_id,),
    ).fetchone()[0] == 1
    assert connection.execute(
        "SELECT COUNT(*) FROM moment_proposal_matches WHERE snapshot_id = ?",
        (legacy.snapshot_id,),
    ).fetchone()[0] == 1


def test_legacy_pending_resolution_is_concurrent_idempotent_and_conflict_safe(
    connection, tmp_path
):
    video_path = tmp_path / "legacy-concurrent-video.mp4"
    first = _persist(
        connection, tmp_path, video_path, "riding motorcycle"
    )
    moment = MomentService(connection).list_for_video(first.video_id)[0]
    legacy = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.1, 4.1), timeline_max_gap=_OMIT_MAX_GAP,
    )
    proposal = MomentService(connection).list_pending_proposals(
        video_id=first.video_id
    )[0]

    def resolve(_):
        with connect_database(tmp_path / "library.sqlite3") as worker_connection:
            return MomentService(worker_connection).resolve_pending_proposal(
                legacy.snapshot_id,
                proposal["proposal_key"],
                decision="associate",
                moment_id=moment.id,
                actor="concurrent-legacy-reviewer",
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        resolutions = list(executor.map(resolve, range(2)))
    assert resolutions[0] == resolutions[1]
    with pytest.raises(ValueError, match="already resolved differently"):
        MomentService(connection).resolve_pending_proposal(
            legacy.snapshot_id,
            proposal["proposal_key"],
            decision="discard",
            actor="conflicting-legacy-reviewer",
        )
    assert connection.execute(
        "SELECT COUNT(*) FROM moment_proposal_resolutions WHERE snapshot_id = ?",
        (legacy.snapshot_id,),
    ).fetchone()[0] == 1
    assert connection.execute(
        "SELECT COUNT(*) FROM moment_proposal_matches WHERE snapshot_id = ?",
        (legacy.snapshot_id,),
    ).fetchone()[0] == 1


def test_legacy_pending_proposal_rejects_manual_association_to_another_video(
    connection, tmp_path
):
    original = _persist(
        connection, tmp_path, tmp_path / "legacy-video.mp4", "riding motorcycle"
    )
    other = _persist(
        connection, tmp_path, tmp_path / "other-video.mp4", "riding motorcycle"
    )
    legacy = _persist(
        connection, tmp_path, tmp_path / "legacy-video.mp4", "riding motorcycle",
        timestamps=(2.1, 4.1), timeline_max_gap=_OMIT_MAX_GAP,
    )
    service = MomentService(connection)
    pending = service.list_pending_proposals(video_id=original.video_id)[0]
    other_moment = service.list_for_video(other.video_id)[0]

    with pytest.raises(ValueError, match="different video"):
        service.resolve_pending_proposal(
            legacy.snapshot_id,
            pending["proposal_key"],
            decision="associate",
            moment_id=other_moment.id,
            actor="legacy-reviewer",
        )
    assert service.list_pending_proposals(video_id=original.video_id)




def test_insufficient_matching_evidence_is_not_associated_automatically(
    connection, tmp_path, monkeypatch
):
    video_path = tmp_path / "insufficient-match.mp4"
    def defer_generation(*_args, **_kwargs):
        raise RuntimeError("defer generation until the sparse candidate is prepared")

    with monkeypatch.context() as context:
        context.setattr(MomentService, "generate_from_snapshot", defer_generation)
        first = _persist(
            connection, tmp_path, video_path, "riding motorcycle",
            timestamps=(2.0, 4.0),
        )

    service = MomentService(connection)
    service.create_candidate(
        video_id=first.video_id,
        snapshot_id=first.snapshot_id,
        observed_start_seconds=2.0,
        observed_end_seconds=4.0,
        suggested_start_seconds=2.0,
        suggested_end_seconds=4.0,
        title="Sparse synthetic candidate",
        categories=[{"category": "pilotagem", "role": "primary"}],
        evidence=[{
            "event_type": "riding motorcycle",
            "source": "synthetic_detector",
            "timestamp_seconds": 2.0,
            "state": "present",
            "confidence": 0.9,
        }],
        moment_id="sparse-candidate",
    )
    _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.0, 4.0),
    )

    moments = service.list_for_video(first.video_id)
    assert len(moments) == 1
    assert len(service.list_versions(moments[0].id)) == 1
    assert connection.execute(
        "SELECT COUNT(*) FROM pending_moment_proposals"
    ).fetchone()[0] == 1


def test_reanalysis_preserves_human_edits_and_prior_evidence(
    connection, tmp_path
):
    video_path = tmp_path / "reviewed-event.mp4"
    first = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.0, 4.0),
    )
    service = MomentService(connection)
    moment = service.list_for_video(first.video_id)[0]
    service.revise(
        moment.id,
        actor="synthetic-reviewer",
        start_seconds=1.5,
        end_seconds=4.5,
        title="Reviewed synthetic moment",
        categories=[{"category": "estradas", "role": "primary"}],
    )
    _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.4, 4.4),
    )

    revised = service.get(moment.id)
    current = service.get_current_version(moment.id)
    versions = service.list_versions(moment.id)
    assert revised is not None
    assert current.current_title == "Reviewed synthetic moment"
    assert (
        current.current_start_seconds,
        current.current_end_seconds,
    ) == (1.5, 4.5)
    assert [item.category for item in service.list_categories(current.id)] == [
        "estradas"
    ]
    assert len(versions) == 3
    assert len(service.list_evidence(versions[0].id)) == 2
    assert len(service.list_evidence(versions[-1].id)) == 2
    assert any(item.action == "reanalysis" for item in service.list_history(moment.id))


def test_concurrent_generations_across_snapshots_reuse_one_moment(
    connection, tmp_path, monkeypatch
):
    video_path = tmp_path / "concurrent-events.mp4"

    def skip_generation(*_args, **_kwargs):
        raise RuntimeError("defer generation until both snapshots exist")

    with monkeypatch.context() as context:
        context.setattr(MomentService, "generate_from_snapshot", skip_generation)
        first = _persist(
            connection, tmp_path, video_path, "riding motorcycle",
            timestamps=(2.0, 4.0),
        )
        second = _persist(
            connection, tmp_path, video_path, "riding motorcycle",
            timestamps=(2.4, 4.4),
        )

    assert first.snapshot_id != second.snapshot_id
    database_path = tmp_path / "library.sqlite3"

    def generate(snapshot_id):
        with connect_database(database_path) as worker_connection:
            return MomentService(worker_connection).generate_from_snapshot(
                snapshot_id, category_map=EVENT_CATEGORY_MAP
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(generate, (first.snapshot_id, second.snapshot_id)))

    assert all(len(result.created_moments) + len(result.existing_moment_ids) == 1
               for result in results)
    assert len(MomentService(connection).list_for_video(first.video_id)) == 1
    assert connection.execute(
        "SELECT COUNT(*) FROM moment_proposal_matches"
    ).fetchone()[0] == 2


def test_automatic_generation_keeps_videos_isolated(connection, tmp_path):
    first = _persist(
        connection,
        tmp_path,
        tmp_path / "video-one.mp4",
        "event_one",
        category_map={"event_one": "category-one"},
    )
    second = _persist(
        connection,
        tmp_path,
        tmp_path / "video-two.mp4",
        "event_two",
        category_map={"event_two": "category-two"},
    )

    service = MomentService(connection)
    first_moments = service.list_for_video(first.video_id)
    second_moments = service.list_for_video(second.video_id)
    assert len(first_moments) == len(second_moments) == 1
    assert first_moments[0].id != second_moments[0].id
    first_version = service.get_current_version(first_moments[0].id)
    second_version = service.get_current_version(second_moments[0].id)
    assert first_version.snapshot_id == first.snapshot_id
    assert second_version.snapshot_id == second.snapshot_id
    assert [
        item.category for item in service.list_categories(first_version.id)
    ] == ["category-one"]
    assert [
        item.category for item in service.list_categories(second_version.id)
    ] == ["category-two"]


def test_missing_explicit_category_is_withheld_without_inventing_one(
    connection, tmp_path
):
    result = _persist(
        connection,
        tmp_path,
        tmp_path / "video-one.mp4",
        "custom_event",
    )

    assert result.generated_moment_count == 0
    assert result.withheld_moments[0][1] == "unmapped_event_type"
    assert MomentService(connection).list_for_video(result.video_id) == []


def test_default_map_classifies_explicit_motorcycle_riding_action(
    connection, tmp_path
):
    result = _persist(
        connection,
        tmp_path,
        tmp_path / "video-riding.mp4",
        "riding motorcycle",
    )

    assert result.generated_moment_count == 1
    service = MomentService(connection)
    moment = service.list_for_video(result.video_id)[0]
    version = service.get_current_version(moment.id)
    assert [item.category for item in service.list_categories(version.id)] == [
        "pilotagem"
    ]
    repeated = service.generate_from_snapshot(
        result.snapshot_id,
        category_map=EVENT_CATEGORY_MAP,
    )
    assert repeated.created_moments == ()
    assert len(repeated.existing_moment_ids) == 1
    assert len(service.list_for_video(result.video_id)) == 1


@pytest.mark.parametrize("event_type", ["motorcycle", "turning"])
def test_ambiguous_object_or_action_labels_remain_unmapped(
    connection, tmp_path, event_type
):
    result = _persist(
        connection,
        tmp_path,
        tmp_path / f"video-{event_type.replace(' ', '-')}.mp4",
        event_type,
    )

    assert result.generated_moment_count == 0
    assert result.withheld_moments[0][1] == "unmapped_event_type"
    assert MomentService(connection).list_for_video(result.video_id) == []


def test_worker_persistence_uses_the_central_category_map(tmp_path):
    video_path = tmp_path / "worker-riding.mp4"
    video_path.write_bytes(b"synthetic-worker-video")
    recorder = CoverageEvidenceRecorder(
        database_path=tmp_path / "worker-library.sqlite3",
        run_id="worker-riding-run",
    )
    try:
        recorder.callback(
            video_path,
            CoverageEvidence(
                stream="video",
                start_seconds=0.0,
                end_seconds=10.0,
                producer="video_decoder",
                evidence_type="decoded_chunk",
                evidence_id="worker-riding-decode",
            ),
        )
        analysis = _analysis("riding motorcycle")
        analysis["_coverage_stream_metadata"] = _VIDEO_COVERAGE_METADATA

        result = worker_persistence.persist_worker_analysis_with_reporting(
            recorder,
            lambda _message: None,
            video_path,
            analysis,
            {},
            False,
        )

        assert result.generated_moment_count == 1
        moment = MomentService(recorder.connection).list_for_video(
            result.video_id
        )[0]
        version = MomentService(recorder.connection).get_current_version(
            moment.id
        )
        assert [
            item.category
            for item in MomentService(recorder.connection).list_categories(
                version.id
            )
        ] == ["pilotagem"]
    finally:
        recorder.close()


def test_generation_failure_does_not_invalidate_persisted_snapshot(
    connection, tmp_path, monkeypatch
):
    def fail_generation(*_args, **_kwargs):
        raise RuntimeError("synthetic generation failure")

    monkeypatch.setattr(MomentService, "generate_from_snapshot", fail_generation)

    result = _persist(
        connection,
        tmp_path,
        tmp_path / "video-one.mp4",
        "custom_event",
        category_map={"custom_event": "user-category"},
    )

    snapshot = AnalysisSnapshotRepository(connection).get(result.snapshot_id)
    assert result.moment_generation_error == (
        "RuntimeError: synthetic generation failure"
    )
    assert snapshot is not None
    assert snapshot.status == "completed"
    assert snapshot.validation_state == "validated"
    assert snapshot.id == AnalysisSnapshotRepository(
        connection
    ).active_for_video(result.video_id).id
    payload = json.loads(Path(result.payload_path).read_text(encoding="utf-8"))
    assert payload["snapshot_id"] == result.snapshot_id
    assert hashlib.sha256(Path(result.payload_path).read_bytes()).hexdigest() == (
        snapshot.content_checksum
    )


def test_worker_callback_reports_generation_failure_as_persisted_snapshot(
    monkeypatch,
):
    result = SnapshotResult(
        video_id="video",
        snapshot_id="snapshot",
        source_fingerprint="fingerprint",
        payload_path="/synthetic/snapshot.json",
        reused_video_asset=False,
        previous_fingerprint=None,
        moment_generation_error="RuntimeError: generation failed",
    )
    monkeypatch.setattr(
        worker_persistence,
        "persist_worker_analysis",
        lambda *_args, **_kwargs: result,
    )
    messages = []

    reported = worker_persistence.persist_worker_analysis_with_reporting(
        object(), messages.append, video_path="video.mp4",
        analysis_data={}, analysis_parameters={}, from_cache=False,
    )

    assert reported is result
    assert len(messages) == 1
    assert "Snapshot persisted: snapshot" in messages[0]
    assert "moment generation failed" in messages[0]
    assert "persistence failed" not in messages[0]


def test_worker_callback_reports_snapshot_persistence_failure_and_reraises(
    monkeypatch,
):
    def fail_persistence(*_args, **_kwargs):
        raise OSError("synthetic persistence failure")

    monkeypatch.setattr(
        worker_persistence, "persist_worker_analysis", fail_persistence
    )
    messages = []

    with pytest.raises(OSError, match="synthetic persistence failure"):
        worker_persistence.persist_worker_analysis_with_reporting(
            object(), messages.append, video_path="video.mp4",
            analysis_data={}, analysis_parameters={}, from_cache=False,
        )

    assert len(messages) == 1
    assert "Snapshot persistence failed" in messages[0]
    assert "no snapshot was reported as persisted" in messages[0]


def test_concurrent_generation_of_same_snapshot_is_idempotent(
    connection, tmp_path, monkeypatch
):
    def skip_generation(*_args, **_kwargs):
        raise RuntimeError("defer generation until both workers start")

    with monkeypatch.context() as context:
        context.setattr(MomentService, "generate_from_snapshot", skip_generation)
        result = _persist(
            connection,
            tmp_path,
            tmp_path / "video-one.mp4",
            "custom_event",
            category_map={"custom_event": "user-category"},
        )

    barrier = Barrier(2)
    database_path = tmp_path / "library.sqlite3"

    def generate(_):
        with connect_database(database_path) as worker_connection:
            barrier.wait()
            return MomentService(worker_connection).generate_from_snapshot(
                result.snapshot_id,
                category_map={"custom_event": "user-category"},
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        generated = list(executor.map(generate, range(2)))

    assert sum(len(item.created_moments) for item in generated) == 1
    assert sum(len(item.existing_moment_ids) for item in generated) == 1
    assert len(MomentService(connection).list_for_video(result.video_id)) == 1


def test_partial_generation_failure_can_be_retried_without_duplicates(
    connection, tmp_path, monkeypatch
):
    events = ("event_one", "event_two")
    categories = {
        "event_one": "user-category-one",
        "event_two": "user-category-two",
    }
    original_create = MomentRepository.create
    attempts = 0

    def fail_after_one_candidate(self, **candidate):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            raise RuntimeError("synthetic second-candidate failure")
        return original_create(self, **candidate)

    monkeypatch.setattr(MomentRepository, "create", fail_after_one_candidate)
    result = _persist(
        connection,
        tmp_path,
        tmp_path / "video-one.mp4",
        events,
        category_map=categories,
    )
    assert result.moment_generation_error == (
        "RuntimeError: synthetic second-candidate failure"
    )
    service = MomentService(connection)
    assert len(service.list_for_video(result.video_id)) == 1

    monkeypatch.setattr(MomentRepository, "create", original_create)
    retry = service.generate_from_snapshot(
        result.snapshot_id,
        category_map=categories,
    )

    assert len(retry.created_moments) == 1
    assert len(retry.existing_moment_ids) == 1
    assert len(service.list_for_video(result.video_id)) == 2




def test_repeating_snapshot_persistence_does_not_duplicate_moment(
    connection, tmp_path
):
    video_path = tmp_path / "repeated-video.mp4"
    first = _persist(
        connection, tmp_path, video_path, "riding motorcycle"
    )
    second = _persist(
        connection, tmp_path, video_path, "riding motorcycle"
    )

    assert first.video_id == second.video_id
    assert len(MomentService(connection).list_for_video(first.video_id)) == 1


def _use_api_database(monkeypatch, tmp_path):
    monkeypatch.setattr(
        sidecar_server, "database_path", lambda: tmp_path / "library.sqlite3"
    )


def test_pending_proposal_api_lists_edits_approves_and_removes_proposal(
    connection, tmp_path, monkeypatch
):
    _use_api_database(monkeypatch, tmp_path)
    _, snapshot, proposal_key, candidate_ids = _create_ambiguous_proposal(
        connection, tmp_path, monkeypatch, "api-approve"
    )
    listed = __import__("asyncio").run(
        sidecar_server.library_list_pending_moment_proposals(snapshot.video_id)
    )
    assert len(listed["proposals"]) == 1
    assert listed["proposals"][0]["snapshot_id"] == snapshot.snapshot_id

    resolved = __import__("asyncio").run(
        sidecar_server.library_resolve_pending_moment_proposal(
            snapshot.snapshot_id,
            proposal_key,
            sidecar_server.MomentProposalResolutionRequest(
                actor="reviewer",
                decision="approve",
                moment_id=candidate_ids[0],
                title="Título revisado",
                start_seconds=1.5,
                end_seconds=4.5,
                categories=[{"category": "paisagem", "role": "primary"}],
            ),
        )
    )
    assert resolved["action"] == "approve"
    assert resolved["moment"]["review_status"] == "approved"
    assert resolved["moment"]["current_version"]["current_title"] == "Título revisado"
    assert resolved["moment"]["current_version"]["current_start_seconds"] == 1.5
    assert resolved["moment"]["current_version"]["current_end_seconds"] == 4.5
    assert __import__("asyncio").run(
        sidecar_server.library_list_pending_moment_proposals(snapshot.video_id)
    )["proposals"] == []


def test_pending_proposal_api_rejects_and_removes_proposal(
    connection, tmp_path, monkeypatch
):
    _use_api_database(monkeypatch, tmp_path)
    _, snapshot, proposal_key, _ = _create_ambiguous_proposal(
        connection, tmp_path, monkeypatch, "api-reject"
    )
    resolved = __import__("asyncio").run(
        sidecar_server.library_resolve_pending_moment_proposal(
            snapshot.snapshot_id,
            proposal_key,
            sidecar_server.MomentProposalResolutionRequest(
                decision="reject", actor="reviewer"
            ),
        )
    )
    assert resolved["action"] == "reject"
    assert resolved["resolution"]["decision"] == "discarded"
    assert resolved["moment"] is None
    assert __import__("asyncio").run(
        sidecar_server.library_list_pending_moment_proposals(snapshot.video_id)
    )["proposals"] == []


def test_pending_proposal_api_associates_and_reports_unavailable_on_conflict(
    connection, tmp_path, monkeypatch
):
    import asyncio
    from modules.mototurismo.library.database import utc_now

    _use_api_database(monkeypatch, tmp_path)
    _, snapshot, proposal_key, candidate_ids = _create_ambiguous_proposal(
        connection, tmp_path, monkeypatch, "api-associate"
    )
    proposal = MomentService(connection).list_pending_proposals()[0]
    competing_key = "competing-proposal"
    connection.execute(
        """
        INSERT INTO pending_moment_proposals(
            snapshot_id, video_id, proposal_key, proposal_json,
            compatible_moment_ids_json, matching_status, created_at
        ) VALUES (?, ?, ?, ?, ?, 'candidates_known', ?)
        """,
        (snapshot.snapshot_id, snapshot.video_id, competing_key,
         json.dumps(proposal["proposal"]), json.dumps(list(candidate_ids)), utc_now()),
    )
    associated = asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
        snapshot.snapshot_id, proposal_key,
        sidecar_server.MomentProposalResolutionRequest(
            decision="associate", actor="reviewer", moment_id=candidate_ids[0],
            title="Associação revisada", start_seconds=1.8, end_seconds=4.2,
        ),
    ))
    assert associated["action"] == "associate"
    assert associated["moment"]["current_version"]["current_title"] == "Associação revisada"

    with pytest.raises(HTTPException) as exc:
        asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
            snapshot.snapshot_id, competing_key,
            sidecar_server.MomentProposalResolutionRequest(
                decision="associate", actor="reviewer", moment_id=candidate_ids[0],
            ),
        ))
    assert exc.value.status_code == 409
    assert exc.value.detail["unavailable_moment_ids"] == [candidate_ids[0]]


def test_legacy_proposal_api_allows_same_video_association_and_rejects_other_video(
    connection, tmp_path, monkeypatch
):
    import asyncio

    _use_api_database(monkeypatch, tmp_path)
    video_path = tmp_path / "api-legacy.mp4"
    first = _persist(connection, tmp_path, video_path, "riding motorcycle")
    original = MomentService(connection).list_for_video(first.video_id)[0]
    legacy = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timeline_max_gap=_OMIT_MAX_GAP,
    )
    pending = MomentService(connection).list_pending_proposals(video_id=first.video_id)[0]
    assert pending["matching_status"] == "historical_tolerance_missing"

    other = _persist(connection, tmp_path, tmp_path / "api-other-video.mp4", "riding motorcycle")
    other_moment = MomentService(connection).list_for_video(other.video_id)[0]
    with pytest.raises(HTTPException) as cross_video:
        asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
            legacy.snapshot_id, pending["proposal_key"],
            sidecar_server.MomentProposalResolutionRequest(
                decision="associate", actor="reviewer", moment_id=other_moment.id,
            ),
        ))
    assert cross_video.value.status_code == 422

    resolved = asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
        legacy.snapshot_id, pending["proposal_key"],
        sidecar_server.MomentProposalResolutionRequest(
            decision="associate", actor="reviewer", moment_id=original.id,
        ),
    ))
    assert resolved["resolution"]["moment_id"] == original.id

    create_video = _persist(
        connection, tmp_path, tmp_path / "api-legacy-create.mp4",
        "riding motorcycle",
    )
    create_pending = _persist(
        connection, tmp_path, tmp_path / "api-legacy-create.mp4",
        "riding motorcycle", timeline_max_gap=_OMIT_MAX_GAP,
    )
    create_proposal = MomentService(connection).list_pending_proposals(
        video_id=create_video.video_id
    )[0]
    created = asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
        create_pending.snapshot_id, create_proposal["proposal_key"],
        sidecar_server.MomentProposalResolutionRequest(
            decision="approve", actor="reviewer", title="Proposta legada aprovada",
            start_seconds=1.7, end_seconds=4.3,
        ),
    ))
    assert created["moment"]["review_status"] == "approved"
    assert created["moment"]["current_version"]["current_title"] == (
        "Proposta legada aprovada"
    )


def test_pending_proposal_api_load_failure_is_not_an_empty_list(monkeypatch):
    def fail(_callback):
        raise RuntimeError("temporary library read failure")

    monkeypatch.setattr(sidecar_server, "_library_mutation_read", fail)
    with pytest.raises(RuntimeError, match="temporary library read failure"):
        __import__("asyncio").run(
            sidecar_server.library_list_pending_moment_proposals("video")
        )


def test_legacy_proposal_api_approve_existing_moment_updates_without_duplicating(
    connection, tmp_path, monkeypatch
):
    import asyncio

    _use_api_database(monkeypatch, tmp_path)
    video_path = tmp_path / "api-legacy-approve-existing.mp4"
    first = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.0, 4.0),
    )
    service = MomentService(connection)
    original = service.list_for_video(first.video_id)[0]
    original_v1 = service.get_current_version(original.id)
    original_v1_evidence = service.list_evidence(original_v1.id)
    assert original.review_status == "pending_review"
    assert len(original_v1_evidence) == 2

    legacy = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.1, 4.1), timeline_max_gap=_OMIT_MAX_GAP,
    )
    pending = service.list_pending_proposals(video_id=first.video_id)
    assert len(pending) == 1
    proposal = pending[0]
    assert proposal["matching_status"] == "historical_tolerance_missing"

    request = sidecar_server.MomentProposalResolutionRequest(
        decision="approve",
        actor="reviewer",
        moment_id=original.id,
        title="Momento atualizado",
        start_seconds=2.0,
        end_seconds=4.1,
        categories=[{"category": "pilotagem", "role": "primary"}],
    )
    resolved = asyncio.run(
        sidecar_server.library_resolve_pending_moment_proposal(
            legacy.snapshot_id, proposal["proposal_key"], request,
        )
    )
    assert resolved["action"] == "approve"
    assert resolved["resolution"]["decision"] == "associated"
    assert resolved["resolution"]["moment_id"] == original.id
    assert resolved["moment"]["id"] == original.id
    assert resolved["moment"]["review_status"] == "approved"
    assert resolved["moment"]["current_version"]["version_number"] == 2
    assert resolved["moment"]["current_version"]["snapshot_id"] == legacy.snapshot_id
    assert resolved["moment"]["current_version"]["current_title"] == "Momento atualizado"
    assert resolved["moment"]["current_version"]["current_start_seconds"] == 2.0
    assert resolved["moment"]["current_version"]["current_end_seconds"] == 4.1
    assert len(resolved["moment"]["evidence"]) == 2
    assert {item["timestamp_seconds"] for item in resolved["moment"]["evidence"]} == {
        2.1, 4.1
    }

    assert len(service.list_for_video(first.video_id)) == 1
    versions = service.list_versions(original.id)
    assert [version.version_number for version in versions] == [1, 2]
    assert versions[0].id == original_v1.id
    assert len(service.list_evidence(versions[0].id)) == 2
    assert {item.timestamp_seconds for item in service.list_evidence(versions[0].id)} == {
        2.0, 4.0
    }
    assert len(service.list_evidence(versions[1].id)) == 2
    assert {item.timestamp_seconds for item in service.list_evidence(versions[1].id)} == {
        2.1, 4.1
    }
    actions = [entry.action for entry in service.list_history(original.id)]
    assert actions == ["created", "reanalysis", "approved"]
    assert asyncio.run(
        sidecar_server.library_list_pending_moment_proposals(first.video_id)
    )["proposals"] == []

    repeated = asyncio.run(
        sidecar_server.library_resolve_pending_moment_proposal(
            legacy.snapshot_id, proposal["proposal_key"], request,
        )
    )
    assert repeated["resolution"] == resolved["resolution"]
    assert len(service.list_versions(original.id)) == 2
    assert connection.execute(
        "SELECT COUNT(*) FROM moment_evidence WHERE snapshot_id = ?",
        (legacy.snapshot_id,),
    ).fetchone()[0] == 2


def test_legacy_proposal_api_approve_rejects_other_video_conflict_and_rejected_moment(
    connection, tmp_path, monkeypatch
):
    import asyncio
    from modules.mototurismo.library.database import utc_now

    _use_api_database(monkeypatch, tmp_path)
    video_path = tmp_path / "api-legacy-guards.mp4"
    first = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.0, 4.0),
    )
    other = _persist(
        connection, tmp_path, tmp_path / "api-legacy-guards-other.mp4",
        "riding motorcycle", timestamps=(2.0, 4.0),
    )
    service = MomentService(connection)
    original = service.list_for_video(first.video_id)[0]
    other_moment = service.list_for_video(other.video_id)[0]

    legacy = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.1, 4.1), timeline_max_gap=_OMIT_MAX_GAP,
    )
    proposal = service.list_pending_proposals(video_id=first.video_id)[0]

    with pytest.raises(HTTPException) as cross_video:
        asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
            legacy.snapshot_id, proposal["proposal_key"],
            sidecar_server.MomentProposalResolutionRequest(
                decision="approve", actor="reviewer", moment_id=other_moment.id,
            ),
        ))
    assert cross_video.value.status_code == 422
    assert len(service.list_for_video(first.video_id)) == 1
    assert len(service.list_pending_proposals(video_id=first.video_id)) == 1

    # Rejected moment must not be silently approved via proposal resolution.
    service.reject(original.id, actor="reviewer")
    with pytest.raises(HTTPException) as rejected_exc:
        asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
            legacy.snapshot_id, proposal["proposal_key"],
            sidecar_server.MomentProposalResolutionRequest(
                decision="approve", actor="reviewer", moment_id=original.id,
            ),
        ))
    assert rejected_exc.value.status_code == 422
    assert service.get(original.id).review_status == "rejected"
    assert len(service.list_versions(original.id)) == 1
    assert len(service.list_pending_proposals(video_id=first.video_id)) == 1

    service.reopen(original.id, actor="reviewer")
    competing_key = "legacy-competing-proposal"
    connection.execute(
        """
        INSERT INTO pending_moment_proposals(
            snapshot_id, video_id, proposal_key, proposal_json,
            compatible_moment_ids_json, matching_status, created_at
        ) VALUES (?, ?, ?, ?, '[]', 'historical_tolerance_missing', ?)
        """,
        (
            legacy.snapshot_id, first.video_id, competing_key,
            json.dumps(proposal["proposal"]), utc_now(),
        ),
    )
    asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
        legacy.snapshot_id, proposal["proposal_key"],
        sidecar_server.MomentProposalResolutionRequest(
            decision="approve", actor="reviewer", moment_id=original.id,
        ),
    ))
    with pytest.raises(HTTPException) as conflict_exc:
        asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
            legacy.snapshot_id, competing_key,
            sidecar_server.MomentProposalResolutionRequest(
                decision="approve", actor="reviewer", moment_id=original.id,
            ),
        ))
    assert conflict_exc.value.status_code == 409
    assert conflict_exc.value.detail["unavailable_moment_ids"] == [original.id]


def test_legacy_proposal_associate_preserves_review_status_and_versions(
    connection, tmp_path
):
    video_path = tmp_path / "legacy-associate-preserve-status.mp4"
    first = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.0, 4.0),
    )
    service = MomentService(connection)
    original = service.list_for_video(first.video_id)[0]
    original_v1 = service.get_current_version(original.id)
    assert original.review_status == "pending_review"

    legacy = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.1, 4.1), timeline_max_gap=_OMIT_MAX_GAP,
    )
    proposal = service.list_pending_proposals(video_id=first.video_id)[0]
    first_res = service.resolve_pending_proposal(
        legacy.snapshot_id,
        proposal["proposal_key"],
        decision="associate",
        moment_id=original.id,
        actor="reviewer",
    )
    second_res = service.resolve_pending_proposal(
        legacy.snapshot_id,
        proposal["proposal_key"],
        decision="associate",
        moment_id=original.id,
        actor="reviewer",
    )
    assert second_res == first_res

    refreshed = service.get(original.id)
    assert refreshed.review_status == "pending_review"
    assert len(service.list_for_video(first.video_id)) == 1
    versions = service.list_versions(original.id)
    assert [v.version_number for v in versions] == [1, 2]
    assert versions[0].id == original_v1.id
    assert len(service.list_evidence(versions[0].id)) == 2
    assert len(service.list_evidence(versions[1].id)) == 2
    assert [entry.action for entry in service.list_history(original.id)] == [
        "created", "reanalysis"
    ]


def test_proposal_resolution_action_idempotency_and_conflicts_via_api(
    connection, tmp_path, monkeypatch
):
    import asyncio

    _use_api_database(monkeypatch, tmp_path)

    # Case 1: associate -> associate (idempotent), associate -> approve (409 conflict)
    video_a = tmp_path / "action-assoc-first.mp4"
    first_a = _persist(
        connection, tmp_path, video_a, "riding motorcycle", timestamps=(2.0, 4.0)
    )
    service = MomentService(connection)
    moment_a = service.list_for_video(first_a.video_id)[0]
    legacy_a = _persist(
        connection, tmp_path, video_a, "riding motorcycle",
        timestamps=(2.1, 4.1), timeline_max_gap=_OMIT_MAX_GAP,
    )
    prop_a = service.list_pending_proposals(video_id=first_a.video_id)[0]

    assoc_req = sidecar_server.MomentProposalResolutionRequest(
        decision="associate", actor="reviewer", moment_id=moment_a.id,
    )
    res_a1 = asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
        legacy_a.snapshot_id, prop_a["proposal_key"], assoc_req,
    ))
    res_a2 = asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
        legacy_a.snapshot_id, prop_a["proposal_key"], assoc_req,
    ))
    assert res_a1["resolution"]["resolution_action"] == "associate"
    assert res_a2["resolution"] == res_a1["resolution"]
    assert len(service.list_versions(moment_a.id)) == 2
    assert service.get(moment_a.id).review_status == "pending_review"

    history_before = service.list_history(moment_a.id)
    with pytest.raises(HTTPException) as exc_assoc_to_approve:
        asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
            legacy_a.snapshot_id, prop_a["proposal_key"],
            sidecar_server.MomentProposalResolutionRequest(
                decision="approve", actor="reviewer", moment_id=moment_a.id,
            ),
        ))
    assert exc_assoc_to_approve.value.status_code == 409
    assert "associate" in exc_assoc_to_approve.value.detail["message"]
    assert "approve" in exc_assoc_to_approve.value.detail["message"]
    assert exc_assoc_to_approve.value.detail["unavailable_moment_ids"] == [moment_a.id]
    assert service.get(moment_a.id).review_status == "pending_review"
    assert len(service.list_versions(moment_a.id)) == 2
    assert service.list_history(moment_a.id) == history_before

    # Case 2: approve -> approve (idempotent), approve -> associate (409, never downgrades)
    video_b = tmp_path / "action-approve-first.mp4"
    first_b = _persist(
        connection, tmp_path, video_b, "riding motorcycle", timestamps=(2.0, 4.0)
    )
    moment_b = service.list_for_video(first_b.video_id)[0]
    legacy_b = _persist(
        connection, tmp_path, video_b, "riding motorcycle",
        timestamps=(2.1, 4.1), timeline_max_gap=_OMIT_MAX_GAP,
    )
    prop_b = service.list_pending_proposals(video_id=first_b.video_id)[0]

    approve_req = sidecar_server.MomentProposalResolutionRequest(
        decision="approve", actor="reviewer", moment_id=moment_b.id,
    )
    res_b1 = asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
        legacy_b.snapshot_id, prop_b["proposal_key"], approve_req,
    ))
    res_b2 = asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
        legacy_b.snapshot_id, prop_b["proposal_key"], approve_req,
    ))
    assert res_b1["resolution"]["resolution_action"] == "approve"
    assert res_b2["resolution"] == res_b1["resolution"]
    assert len(service.list_versions(moment_b.id)) == 2
    assert service.get(moment_b.id).review_status == "approved"

    history_b_before = service.list_history(moment_b.id)
    with pytest.raises(HTTPException) as exc_approve_to_assoc:
        asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
            legacy_b.snapshot_id, prop_b["proposal_key"],
            sidecar_server.MomentProposalResolutionRequest(
                decision="associate", actor="reviewer", moment_id=moment_b.id,
            ),
        ))
    assert exc_approve_to_assoc.value.status_code == 409
    assert "approve" in exc_approve_to_assoc.value.detail["message"]
    assert "associate" in exc_approve_to_assoc.value.detail["message"]
    assert exc_approve_to_assoc.value.detail["unavailable_moment_ids"] == [moment_b.id]
    assert service.get(moment_b.id).review_status == "approved"
    assert len(service.list_versions(moment_b.id)) == 2
    assert service.list_history(moment_b.id) == history_b_before


def test_legacy_resolution_with_null_action_returns_conflict_without_guessing(
    connection, tmp_path, monkeypatch
):
    import asyncio
    from modules.mototurismo.library.database import utc_now

    _use_api_database(monkeypatch, tmp_path)
    video_path = tmp_path / "null-resolution-action.mp4"
    first = _persist(
        connection, tmp_path, video_path, "riding motorcycle", timestamps=(2.0, 4.0)
    )
    service = MomentService(connection)
    moment = service.list_for_video(first.video_id)[0]
    legacy = _persist(
        connection, tmp_path, video_path, "riding motorcycle",
        timestamps=(2.1, 4.1), timeline_max_gap=_OMIT_MAX_GAP,
    )
    proposal = service.list_pending_proposals(video_id=first.video_id)[0]
    service.repository.reconcile(
        moment.id,
        snapshot_id=legacy.snapshot_id,
        observed_start_seconds=2.1,
        observed_end_seconds=4.1,
        suggested_start_seconds=2.1,
        suggested_end_seconds=4.1,
        title=proposal["proposal"]["title"],
        categories=proposal["proposal"]["categories"],
        evidence=proposal["proposal"]["evidence"],
        actor="legacy",
    )
    connection.execute(
        """
        INSERT INTO moment_proposal_resolutions(
            snapshot_id, video_id, proposal_key, decision,
            resolution_action, moment_id, actor, resolved_at
        ) VALUES (?, ?, ?, 'associated', NULL, ?, 'legacy', ?)
        """,
        (legacy.snapshot_id, first.video_id, proposal["proposal_key"], moment.id, utc_now()),
    )
    for decision in ("approve", "associate"):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(sidecar_server.library_resolve_pending_moment_proposal(
                legacy.snapshot_id, proposal["proposal_key"],
                sidecar_server.MomentProposalResolutionRequest(
                    decision=decision, actor="reviewer", moment_id=moment.id,
                ),
            ))
        assert exc.value.status_code == 409
        assert "before the original action was recorded" in exc.value.detail["message"]
        assert service.get(moment.id).review_status == "pending_review"
