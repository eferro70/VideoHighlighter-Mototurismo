import json
from pathlib import Path

import pytest

from modules.mototurismo.library.database import (
    connect_database,
    connect_database_readonly,
)
from modules.mototurismo.library.repositories.analysis_snapshots import (
    AnalysisSnapshotRepository,
)
from modules.mototurismo.library.repositories.video_assets import (
    VideoAssetRepository,
)
from modules.mototurismo.library.service import LibraryService
from modules.mototurismo.library.repositories.analysis_snapshots import (
    AnalysisSnapshotRepository,
    SnapshotError,
)


def create_active_snapshot(connection, tmp_path, video):
    payload_path = tmp_path / "analysis.json"
    payload_path.write_text(
        json.dumps({
            "snapshot_schema": "mototurismo-analysis/1",
            "snapshot_id": "snapshot-test",
            "video_id": video.id,
            "source": {
                "content_fingerprint": "source-fingerprint"
            },
            "analysis": {
                "snapshot_id": "snapshot-test",
                "video_id": video.id,
                "pipeline_version": "test",
                "analysis_key": "analysis-test",
            },
            "payload": {
                "video_metadata": {"duration": 12.0},
                "event_timeline": [],
            },
        }),
        encoding="utf-8",
    )

    repository = AnalysisSnapshotRepository(connection)
    snapshot = repository.create(
        video_id=video.id,
        schema_version="mototurismo-analysis/1",
        pipeline_version="test",
        analysis_key="analysis-test",
        payload_ref=payload_path,
        coverage={"transcript": "complete"},
        source_fingerprint="source-fingerprint",
        snapshot_id="snapshot-test",
    )
    snapshot = repository.complete(repository.validate(snapshot.id))
    repository.activate(video.id, snapshot.id)
    return snapshot, payload_path


def create_database_with_video(tmp_path):
    db_path = tmp_path / "library.sqlite3"
    with connect_database(db_path) as connection:
        video = VideoAssetRepository(connection).create(
            "original.mp4",
            content_fingerprint="source-fingerprint",
            video_id="video-test",
        )
    return db_path, video


def test_video_without_active_snapshot_is_not_analyzed(tmp_path):
    db_path, video = create_database_with_video(tmp_path)

    with connect_database_readonly(db_path) as connection:
        result = LibraryService(connection).get_video_details(video.id)

    assert result["analysis_status"] == "not_analyzed"
    assert result["snapshot"] is None
    assert result["analysis_payload"] is None


def test_video_with_intact_snapshot_returns_payload(tmp_path):
    db_path, video = create_database_with_video(tmp_path)

    with connect_database(db_path) as connection:
        snapshot, _ = create_active_snapshot(connection, tmp_path, video)

    with connect_database_readonly(db_path) as connection:
        result = LibraryService(connection).get_video_details(video.id)

    assert result["analysis_status"] == "available"
    assert result["snapshot"].id == snapshot.id
    assert result["analysis_payload"]["payload"]["video_metadata"]["duration"] == 12.0


def test_video_with_missing_payload_is_unavailable(tmp_path):
    db_path, video = create_database_with_video(tmp_path)

    with connect_database(db_path) as connection:
        _, payload_path = create_active_snapshot(connection, tmp_path, video)

    payload_path.unlink()

    with connect_database_readonly(db_path) as connection:
        result = LibraryService(connection).get_video_details(video.id)

    assert result["analysis_status"] == "unavailable"
    assert result["analysis_payload"] is None


def test_video_with_changed_payload_is_invalid(tmp_path):
    db_path, video = create_database_with_video(tmp_path)

    with connect_database(db_path) as connection:
        _, payload_path = create_active_snapshot(connection, tmp_path, video)

    payload_path.write_text('{"tampered": true}', encoding="utf-8")

    with connect_database_readonly(db_path) as connection:
        result = LibraryService(connection).get_video_details(video.id)

    assert result["analysis_status"] == "invalid"
    assert result["analysis_payload"] is None


def test_video_with_invalid_json_is_invalid(tmp_path):
    db_path, video = create_database_with_video(tmp_path)

    with connect_database(db_path) as connection:
        _, payload_path = create_active_snapshot(connection, tmp_path, video)

    payload_path.write_text("{invalid json", encoding="utf-8")

    with connect_database_readonly(db_path) as connection:
        result = LibraryService(connection).get_video_details(video.id)

    assert result["analysis_status"] == "invalid"
    assert result["analysis_payload"] is None


def test_missing_video_returns_none(tmp_path):
    db_path, _ = create_database_with_video(tmp_path)

    with connect_database_readonly(db_path) as connection:
        result = LibraryService(connection).get_video_details("missing")

    assert result is None


def test_analysis_query_does_not_modify_database(tmp_path):
    db_path, video = create_database_with_video(tmp_path)

    with connect_database(db_path) as connection:
        create_active_snapshot(connection, tmp_path, video)

    with connect_database_readonly(db_path) as connection:
        service = LibraryService(connection)
        before = connection.execute(
            "SELECT id, active_snapshot_id FROM video_assets"
        ).fetchall()

        result = service.get_video_details(video.id)

        after = connection.execute(
            "SELECT id, active_snapshot_id FROM video_assets"
        ).fetchall()

        assert result["analysis_status"] == "available"
        assert [tuple(row) for row in after] == [tuple(row) for row in before]
        assert connection.execute("PRAGMA query_only").fetchone()[0] == 1


def test_snapshot_integrity_state_error_is_invalid(tmp_path, monkeypatch):
    db_path, video = create_database_with_video(tmp_path)

    with connect_database(db_path) as connection:
        create_active_snapshot(connection, tmp_path, video)

    def raise_state_error(self, snapshot_id):
        raise SnapshotError("Unexpected snapshot state")

    monkeypatch.setattr(
        AnalysisSnapshotRepository,
        "payload_integrity",
        raise_state_error,
    )

    with connect_database_readonly(db_path) as connection:
        result = LibraryService(connection).get_video_details(video.id)

    assert result["analysis_status"] == "invalid"
    assert result["analysis_payload"] is None


def test_snapshot_integrity_io_error_is_unavailable(tmp_path, monkeypatch):
    db_path, video = create_database_with_video(tmp_path)

    with connect_database(db_path) as connection:
        create_active_snapshot(connection, tmp_path, video)

    def raise_io_error(self, snapshot_id):
        try:
            raise PermissionError("Permission denied")
        except OSError as cause:
            raise SnapshotError("Cannot read snapshot payload") from cause

    monkeypatch.setattr(
        AnalysisSnapshotRepository,
        "payload_integrity",
        raise_io_error,
    )

    with connect_database_readonly(db_path) as connection:
        result = LibraryService(connection).get_video_details(video.id)

    assert result["analysis_status"] == "unavailable"
    assert result["analysis_payload"] is None