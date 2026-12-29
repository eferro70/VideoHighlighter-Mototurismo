import json
import sqlite3

import pytest

from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.moment_entities import (
    Moment,
    MomentVersion,
    MomentEvidence,
    MomentCategory,
)


def _active_snapshot(connection, tmp_path):
    from modules.mototurismo.library.repositories.video_assets import VideoAssetRepository
    from modules.mototurismo.library.repositories.analysis_snapshots import AnalysisSnapshotRepository

    video = VideoAssetRepository(connection).create(
        "original.mp4",
        content_fingerprint="source-fingerprint",
        video_id="video-moments",
    )
    payload_path = tmp_path / "moments-analysis.json"
    payload_path.write_text(json.dumps({
        "snapshot_schema": "mototurismo-analysis/1",
        "snapshot_id": "snapshot-moments",
        "video_id": video.id,
        "source": {"content_fingerprint": "source-fingerprint"},
        "analysis": {
            "snapshot_id": "snapshot-moments",
            "video_id": video.id,
            "pipeline_version": "test",
            "analysis_key": "analysis-test",
        },
        "payload": {"video_metadata": {"duration": 60.0}},
    }), encoding="utf-8")
    repository = AnalysisSnapshotRepository(connection)
    snapshot = repository.create(
        video_id=video.id,
        schema_version="mototurismo-analysis/1",
        pipeline_version="test",
        analysis_key="analysis-test",
        payload_ref=payload_path,
        source_fingerprint="source-fingerprint",
        snapshot_id="snapshot-moments",
    )
    snapshot = repository.complete(repository.validate(snapshot.id))
    return video, snapshot


def _insert_moment_and_version(connection):
    connection.execute(
        """
        INSERT INTO moments(id, video_id, review_status, created_at, updated_at)
        VALUES ('moment-1', 'video-moments', 'pending_review', 'now', 'now')
        """
    )
    connection.execute(
        """
        INSERT INTO moment_versions(
            id, moment_id, video_id, snapshot_id, version_number,
            observed_start_seconds, observed_end_seconds,
            suggested_start_seconds, suggested_end_seconds,
            current_start_seconds, current_end_seconds,
            suggested_title, current_title, detector_confidence,
            evidence_strength, confidence_band, created_at
        ) VALUES (
            'version-1', 'moment-1', 'video-moments', 'snapshot-moments', 1,
            42, 51, 42, 51, 42, 51, 'Fogo na estrada', 'Fogo na estrada',
            0.8, 0.75, 'high', 'now'
        )
        """
    )
    connection.execute(
        "UPDATE moments SET current_version_id = 'version-1' WHERE id = 'moment-1'"
    )


def test_migration_nine_is_applied_and_creates_evidence_details_schema(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        row = connection.execute(
            "SELECT version, name FROM schema_migrations ORDER BY version DESC LIMIT 1"
        ).fetchone()
        assert tuple(row) == (9, "moment_evidence_details")
        tables = {
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "moments", "moment_versions", "moment_evidence",
            "moment_categories", "moment_revision_history",
        } <= tables
        evidence_columns = {
            row["name"] for row in connection.execute(
                "PRAGMA table_info(moment_evidence)"
            )
        }
        assert "details_json" in evidence_columns


def test_moment_version_requires_completed_validated_snapshot(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        video, snapshot = _active_snapshot(connection, tmp_path)
        connection.execute(
            "INSERT INTO moments(id, video_id, created_at, updated_at) VALUES (?, ?, 'now', 'now')",
            ("moment-1", video.id),
        )
        with pytest.raises(sqlite3.IntegrityError, match="completed validated snapshot"):
            connection.execute(
                """
                INSERT INTO moment_versions(
                    id, moment_id, video_id, snapshot_id, version_number,
                    observed_start_seconds, observed_end_seconds,
                    suggested_start_seconds, suggested_end_seconds,
                    current_start_seconds, current_end_seconds,
                    suggested_title, current_title, confidence_band, created_at
                ) VALUES ('bad', 'moment-1', ?, 'missing-snapshot', 1,
                          1, 2, 1, 2, 1, 2, 'Teste', 'Teste', 'low', 'now')
                """,
                (video.id,),
            )


def test_versions_evidence_and_categories_are_immutable(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _active_snapshot(connection, tmp_path)
        _insert_moment_and_version(connection)
        connection.execute(
            """
            INSERT INTO moment_evidence(
                moment_version_id, snapshot_id, event_type, source,
                timestamp_seconds, state, confidence
            ) VALUES ('version-1', 'snapshot-moments', 'fire', 'object_detector', 43, 'present', 0.9)
            """
        )
        connection.execute(
            "INSERT INTO moment_categories(moment_version_id, category, role) VALUES ('version-1', 'incidentes', 'primary')"
        )
        with pytest.raises(sqlite3.IntegrityError, match="moment versions are immutable"):
            connection.execute(
                "UPDATE moment_versions SET current_title = 'Alterado' WHERE id = 'version-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="moment evidence is immutable"):
            connection.execute(
                "UPDATE moment_evidence SET state = 'unknown' WHERE moment_version_id = 'version-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="moment version categories cannot be deleted"):
            connection.execute(
                "DELETE FROM moment_categories WHERE moment_version_id = 'version-1'"
            )


def test_one_primary_category_per_version(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _active_snapshot(connection, tmp_path)
        _insert_moment_and_version(connection)
        connection.execute(
            "INSERT INTO moment_categories(moment_version_id, category, role) VALUES ('version-1', 'incidentes', 'primary')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO moment_categories(moment_version_id, category, role) VALUES ('version-1', 'fogo', 'primary')"
            )
        connection.execute(
            "INSERT INTO moment_categories(moment_version_id, category, role) VALUES ('version-1', 'paisagens', 'secondary')"
        )


def test_rejected_moment_identity_is_independent_of_new_versions(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _active_snapshot(connection, tmp_path)
        _insert_moment_and_version(connection)
        connection.execute(
            "UPDATE moments SET review_status = 'rejected', updated_at = 'later' WHERE id = 'moment-1'"
        )
        connection.execute(
            """
            INSERT INTO moment_revision_history(
                moment_id, moment_version_id, action, after_json, actor, created_at
            ) VALUES (
                'moment-1', 'version-1', 'rejected',
                '{"review_status":"rejected"}', 'user', 'later'
            )
            """
        )
        assert connection.execute(
            "SELECT review_status FROM moments WHERE id = 'moment-1'"
        ).fetchone()[0] == "rejected"
        assert connection.execute(
            "SELECT COUNT(*) FROM moment_revision_history WHERE moment_id = 'moment-1'"
        ).fetchone()[0] == 1


def test_moment_entities_validate_intervals_and_confidence():
    with pytest.raises(ValueError, match="observed interval"):
        MomentVersion(
            id="v", moment_id="m", video_id="video", snapshot_id="snapshot",
            version_number=1, observed_start_seconds=5, observed_end_seconds=5,
            suggested_start_seconds=4, suggested_end_seconds=6,
            current_start_seconds=4, current_end_seconds=6,
            suggested_title="Momento", current_title="Momento",
            detector_confidence=None, evidence_strength=None,
            confidence_band="low", created_at="now",
        )
    with pytest.raises(ValueError, match="between 0 and 1"):
        MomentEvidence(
            id=1, moment_version_id="v", snapshot_id="s",
            event_type="fire", source="detector", timestamp_seconds=1,
            state="present", confidence=1.5,
        )
    assert Moment(
        id="m", video_id="video", current_version_id=None,
        review_status="pending_review", created_at="now", updated_at="now",
    ).review_status == "pending_review"
    assert MomentCategory(
        id=1, moment_version_id="v", category="paisagens", role="secondary"
    ).role == "secondary"
