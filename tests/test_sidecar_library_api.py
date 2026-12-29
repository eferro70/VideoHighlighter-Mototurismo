import asyncio
import json

import pytest
from fastapi import HTTPException

import sidecar.server as server
from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.repositories.analysis_snapshots import (
    AnalysisSnapshotRepository,
)
from modules.mototurismo.library.repositories.trips import TripRepository
from modules.mototurismo.library.repositories.video_assets import (
    VideoAssetRepository,
)


@pytest.fixture
def library_db(tmp_path, monkeypatch):
    db_path = tmp_path / "library.sqlite3"

    with connect_database(db_path) as connection:
        trip = TripRepository(connection).create(
            "Viagem de teste",
            date_start="2026-12-01",
            date_end="2026-12-02",
        )
        videos = VideoAssetRepository(connection)
        organized = videos.create(
            "originais/organizado.mp4",
            trip_id=trip.id,
            video_id="video-organized",
            content_fingerprint="source-fingerprint",
        )
        unorganized = videos.create(
            "originais/nao-organizado.mp4",
            video_id="video-unorganized",
        )

    monkeypatch.setattr(server, "database_path", lambda: db_path)

    return db_path, trip, organized, unorganized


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
    return snapshot


def test_api_lists_trips(library_db):
    _, trip, _, _ = library_db

    result = asyncio.run(server.library_list_trips())

    assert result == {"trips": [vars(trip)]}


def test_api_gets_trip(library_db):
    _, trip, _, _ = library_db

    result = asyncio.run(server.library_get_trip(trip.id))

    assert result["trip"]["id"] == trip.id
    assert result["trip"]["name"] == trip.name


def test_api_returns_404_for_missing_trip(library_db):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.library_get_trip("missing"))

    assert exc.value.status_code == 404


def test_api_lists_trip_videos(library_db):
    _, trip, organized, _ = library_db

    result = asyncio.run(server.library_list_trip_videos(trip.id))

    assert [video["id"] for video in result["videos"]] == [organized.id]


def test_api_returns_404_for_videos_of_missing_trip(library_db):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.library_list_trip_videos("missing"))

    assert exc.value.status_code == 404


def test_api_lists_all_videos(library_db):
    _, _, organized, unorganized = library_db

    result = asyncio.run(server.library_list_videos())

    assert [video["id"] for video in result["videos"]] == [
        organized.id,
        unorganized.id,
    ]


def test_api_lists_unorganized_videos(library_db):
    _, _, _, unorganized = library_db

    result = asyncio.run(server.library_list_unorganized_videos())

    assert [video["id"] for video in result["videos"]] == [
        unorganized.id
    ]


def test_api_gets_video_without_analysis(library_db):
    _, _, _, unorganized = library_db

    result = asyncio.run(server.library_get_video(unorganized.id))

    assert result["video"]["id"] == unorganized.id
    assert result["analysis_status"] == "not_analyzed"
    assert result["snapshot"] is None
    assert result["analysis_payload"] is None


def test_api_gets_video_with_valid_analysis(library_db, tmp_path):
    db_path, _, organized, _ = library_db

    with connect_database(db_path) as connection:
        snapshot = create_active_snapshot(connection, tmp_path, organized)

    result = asyncio.run(server.library_get_video(organized.id))

    assert result["analysis_status"] == "available"
    assert result["snapshot"]["id"] == snapshot.id
    assert "payload_ref" not in result["snapshot"]
    assert "content_checksum" not in result["snapshot"]
    assert result["analysis_payload"]["payload"]["video_metadata"] == {
        "duration": 12.0
    }


def test_api_returns_404_for_missing_video(library_db):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.library_get_video("missing"))

    assert exc.value.status_code == 404


def test_api_does_not_modify_database(library_db):
    db_path, _, _, _ = library_db

    with connect_database(db_path) as connection:
        before = connection.execute(
            "SELECT id, trip_id FROM video_assets ORDER BY id"
        ).fetchall()
        migrations_before = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()

    asyncio.run(server.library_list_trips())
    asyncio.run(server.library_list_unorganized_videos())

    with connect_database(db_path) as connection:
        after = connection.execute(
            "SELECT id, trip_id FROM video_assets ORDER BY id"
        ).fetchall()
        migrations_after = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()

    assert [tuple(row) for row in after] == [
        tuple(row) for row in before
    ]
    assert [tuple(row) for row in migrations_after] == [
        tuple(row) for row in migrations_before
    ]
