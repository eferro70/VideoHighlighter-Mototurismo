import json
import sqlite3

import pytest

from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.repositories.analysis_snapshots import AnalysisSnapshotRepository
from modules.mototurismo.library.repositories.video_assets import VideoAssetRepository
from modules.mototurismo.library.repositories.moments import MomentRepository
from modules.mototurismo.moments.service import MomentService


CATEGORIES = [
    {"category": "incidentes", "role": "primary"},
    {"category": "paisagens", "role": "secondary"},
]
EVIDENCE = [
    {"event_type": "fire", "source": "object_detector",
     "timestamp_seconds": 43, "state": "present", "confidence": 0.91},
    {"event_type": "fire", "source": "object_detector",
     "timestamp_seconds": 46, "state": "occluded", "confidence": None},
]


def _snapshot(connection, tmp_path, snapshot_id="snapshot-one"):
    video_repository = VideoAssetRepository(connection)
    video = video_repository.get("video-one")
    if video is None:
        video = video_repository.create(
            "original.mp4", content_fingerprint="fingerprint", video_id="video-one"
        )
    payload = tmp_path / f"{snapshot_id}.json"
    payload.write_text(json.dumps({
        "snapshot_schema": "mototurismo-analysis/1",
        "snapshot_id": snapshot_id,
        "video_id": video.id,
        "source": {"content_fingerprint": "fingerprint"},
        "analysis": {
            "snapshot_id": snapshot_id, "video_id": video.id,
            "pipeline_version": "test", "analysis_key": snapshot_id,
        },
        "payload": {"video_metadata": {"duration": 90.0}},
    }), encoding="utf-8")
    snapshots = AnalysisSnapshotRepository(connection)
    item = snapshots.create(
        video_id=video.id, schema_version="mototurismo-analysis/1",
        pipeline_version="test", analysis_key=snapshot_id,
        payload_ref=payload, source_fingerprint="fingerprint",
        snapshot_id=snapshot_id,
    )
    return video, snapshots.complete(snapshots.validate(item.id))


def _candidate(repo, snapshot_id="snapshot-one"):
    return repo.create(
        video_id="video-one", snapshot_id=snapshot_id,
        observed_start_seconds=42, observed_end_seconds=51,
        suggested_start_seconds=40, suggested_end_seconds=54,
        title="Fogo na estrada", categories=CATEGORIES, evidence=EVIDENCE,
        detector_confidence=0.91, evidence_strength=0.8,
        confidence_band="high", actor="system", moment_id="moment-one",
        version_id="version-one",
    )


def test_create_persists_candidate_categories_evidence_and_audit_atomically(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _snapshot(connection, tmp_path)
        repo = MomentRepository(connection)
        moment = _candidate(repo)
        version = repo.get_current_version(moment.id)
        assert moment.review_status == "pending_review"
        assert version.version_number == 1
        assert (version.suggested_start_seconds, version.current_end_seconds) == (40, 54)
        assert [item.role for item in repo.list_categories(version.id)] == ["primary", "secondary"]
        assert [item.state for item in repo.list_evidence(version.id)] == ["present", "occluded"]
        assert [item.action for item in repo.list_history(moment.id)] == ["created"]


@pytest.mark.parametrize("categories", [
    [],
    [{"category": "paisagens", "role": "secondary"}],
    [
        {"category": "fogo", "role": "primary"},
        {"category": "incidente", "role": "primary"},
    ],
])
def test_create_requires_exactly_one_primary_category_and_rolls_back(tmp_path, categories):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _snapshot(connection, tmp_path)
        repo = MomentRepository(connection)
        with pytest.raises(ValueError, match="exactly one primary"):
            repo.create(
                video_id="video-one", snapshot_id="snapshot-one",
                observed_start_seconds=1, observed_end_seconds=3,
                suggested_start_seconds=1, suggested_end_seconds=3,
                title="Teste", categories=categories, moment_id="bad-moment",
            )
        assert repo.get("bad-moment") is None
        assert connection.execute("SELECT COUNT(*) FROM moment_versions").fetchone()[0] == 0


def test_transcript_evidence_details_are_persisted_and_carried_into_revisions(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _snapshot(connection, tmp_path)
        repo = MomentRepository(connection)
        moment = repo.create(
            video_id="video-one", snapshot_id="snapshot-one",
            observed_start_seconds=42, observed_end_seconds=51,
            suggested_start_seconds=40, suggested_end_seconds=54,
            title="Fogo na estrada", categories=CATEGORIES,
            evidence=[{
                "event_type": "fire", "source": "transcript_rule",
                "timestamp_seconds": 43, "state": "present", "confidence": None,
                "evidence_text": "I can see flames coming from the vehicle.",
                "matched_phrase": "flames coming from",
                "evidence_start_seconds": 42.5,
                "evidence_end_seconds": 43.5,
            }],
            moment_id="moment-transcript", version_id="version-transcript",
        )

        first_version = repo.get_current_version(moment.id)
        first_evidence, = repo.list_evidence(first_version.id)
        assert first_evidence.details == {
            "evidence_text": "I can see flames coming from the vehicle.",
            "matched_phrase": "flames coming from",
            "evidence_start_seconds": 42.5,
            "evidence_end_seconds": 43.5,
        }

        repo.revise(moment.id, actor="user", title="Incêndio na estrada")
        revised_version = repo.get_current_version(moment.id)
        revised_evidence, = repo.list_evidence(revised_version.id)
        assert revised_evidence.details == first_evidence.details


def test_revision_creates_immutable_version_and_preserves_original_suggestion(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _snapshot(connection, tmp_path)
        repo = MomentRepository(connection)
        moment = _candidate(repo)
        repo.revise(
            moment.id, actor="user", start_seconds=39, end_seconds=56,
            title="Incêndio próximo à pista",
            categories=[
                {"category": "incidentes", "role": "primary"},
                {"category": "estradas", "role": "secondary"},
            ],
        )
        versions = repo.list_versions(moment.id)
        assert len(versions) == 2
        edited = repo.get_current_version(moment.id)
        assert (edited.suggested_start_seconds, edited.suggested_end_seconds) == (40, 54)
        assert (edited.current_start_seconds, edited.current_end_seconds) == (39, 56)
        assert edited.suggested_title == "Fogo na estrada"
        assert edited.current_title == "Incêndio próximo à pista"
        assert len(repo.list_evidence(edited.id)) == 2
        assert [item.action for item in repo.list_history(moment.id)] == ["created", "other"]
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute(
                "UPDATE moment_versions SET current_title = 'x' WHERE id = ?",
                (edited.id,),
            )


def test_approval_is_preserved_during_reanalysis_and_audit_is_appended(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _snapshot(connection, tmp_path)
        _snapshot(connection, tmp_path, "snapshot-two")
        service = MomentService(connection)
        moment = _candidate(service.repository)
        service.revise(moment.id, actor="user", start_seconds=39, end_seconds=56)
        approved = service.approve(moment.id, actor="user")
        approved_version = approved.current_version_id
        result = service.reconcile(
            moment.id, snapshot_id="snapshot-two",
            observed_start_seconds=43, observed_end_seconds=53,
            suggested_start_seconds=42, suggested_end_seconds=55,
            title="Fogo detectado novamente", categories=CATEGORIES,
            evidence=[{
                "event_type": "fire", "source": "object_detector",
                "timestamp_seconds": 45, "state": "present", "confidence": 0.95,
            }],
        )
        assert result.review_status == "approved"
        assert result.current_version_id == approved_version
        assert len(service.list_versions(moment.id)) == 3
        history = service.list_history(moment.id)
        assert history[-1].action == "reanalysis"
        assert json.loads(history[-1].after_json)["human_edits_preserved"] is True


def test_rejected_moment_is_not_recreated_or_reopened_by_reanalysis(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _snapshot(connection, tmp_path)
        _snapshot(connection, tmp_path, "snapshot-two")
        service = MomentService(connection)
        moment = _candidate(service.repository)
        rejected = service.reject(moment.id, actor="user")
        rejected_version = rejected.current_version_id
        result = service.reconcile(
            moment.id, snapshot_id="snapshot-two",
            observed_start_seconds=42, observed_end_seconds=52,
            suggested_start_seconds=41, suggested_end_seconds=53,
            title="Nova evidência de fogo", categories=CATEGORIES, evidence=EVIDENCE,
        )
        assert result.review_status == "rejected"
        assert result.current_version_id == rejected_version
        assert len(service.list_for_video("video-one")) == 1
        assert service.list_history(moment.id)[-1].action == "reanalysis"
        with pytest.raises(ValueError, match="explicitly reopened"):
            service.revise(moment.id, actor="user", title="Alteração")
        reopened = service.reopen(moment.id, actor="user")
        assert reopened.review_status == "pending_review"
        edited = service.revise(moment.id, actor="user", title="Reaberto")
        assert edited.current_version_id != rejected_version


def test_reconciliation_updates_pending_suggestion_but_does_not_guess_identity(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _snapshot(connection, tmp_path)
        _snapshot(connection, tmp_path, "snapshot-two")
        service = MomentService(connection)
        moment = _candidate(service.repository)
        result = service.reconcile(
            moment.id, snapshot_id="snapshot-two",
            observed_start_seconds=43, observed_end_seconds=53,
            suggested_start_seconds=42, suggested_end_seconds=55,
            title="Fogo confirmado", categories=CATEGORIES,
            evidence=EVIDENCE,
        )
        assert result.current_version_id != moment.current_version_id
        current = service.get_current_version(moment.id)
        assert current.suggested_title == "Fogo confirmado"
        assert current.current_title == "Fogo confirmado"
        assert current.version_number == 2
        assert len(service.list_for_video("video-one")) == 1
