import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException

import sidecar.server as server
from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.repositories.moments import MomentRepository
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
        unorganized.id,
        organized.id,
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


async def request_video_stream(video_id, *, headers=None, params=None):
    transport = httpx.ASGITransport(app=server.app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as client:
        return await client.get(
            f"/library/videos/{video_id}/stream",
            headers=headers,
            params=params,
        )


def test_api_streams_registered_video(library_db, tmp_path):
    db_path, _, _, unorganized = library_db
    video_path = tmp_path / "source.mp4"
    content = b"registered-video-content"
    video_path.write_bytes(content)
    with connect_database(db_path) as connection:
        VideoAssetRepository(connection).relink(unorganized.id, video_path)

    response = asyncio.run(request_video_stream(unorganized.id))

    assert response.status_code == 200
    assert response.content == content
    assert response.headers["content-type"] == "video/mp4"


def test_api_stream_returns_404_for_unknown_video(library_db):
    response = asyncio.run(request_video_stream("missing"))

    assert response.status_code == 404


def test_api_stream_returns_404_when_registered_file_is_missing(
    library_db, tmp_path
):
    db_path, _, _, unorganized = library_db
    video_path = tmp_path / "removed.mp4"
    video_path.write_bytes(b"will be removed")
    with connect_database(db_path) as connection:
        VideoAssetRepository(connection).relink(unorganized.id, video_path)
    video_path.unlink()

    response = asyncio.run(request_video_stream(unorganized.id))

    assert response.status_code == 404


def test_api_stream_supports_range_requests(library_db, tmp_path):
    db_path, _, _, unorganized = library_db
    video_path = tmp_path / "source.mp4"
    content = b"0123456789abcdef"
    video_path.write_bytes(content)
    with connect_database(db_path) as connection:
        VideoAssetRepository(connection).relink(unorganized.id, video_path)

    response = asyncio.run(request_video_stream(
        unorganized.id,
        headers={"Range": "bytes=5-10"},
    ))

    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 5-10/16"
    assert response.content == content[5:11]


def test_api_stream_does_not_accept_an_arbitrary_file_path(
    library_db, tmp_path
):
    db_path, _, _, unorganized = library_db
    video_path = tmp_path / "registered.mp4"
    arbitrary_path = tmp_path / "outside.mp4"
    video_path.write_bytes(b"registered content")
    arbitrary_path.write_bytes(b"arbitrary content")
    with connect_database(db_path) as connection:
        VideoAssetRepository(connection).relink(unorganized.id, video_path)

    response = asyncio.run(request_video_stream(
        unorganized.id,
        params={"path": str(arbitrary_path)},
    ))

    assert response.status_code == 200
    assert response.content == b"registered content"



def create_moment(db_path, tmp_path, video, *, moment_id="moment-api"):
    with connect_database(db_path) as connection:
        snapshot = create_active_snapshot(connection, tmp_path, video)
        return MomentRepository(connection).create(
            video_id=video.id,
            snapshot_id=snapshot.id,
            observed_start_seconds=40,
            observed_end_seconds=52,
            suggested_start_seconds=39,
            suggested_end_seconds=54,
            title="Fogo na estrada",
            categories=[
                {"category": "incidentes", "role": "primary"},
                {"category": "estradas", "role": "secondary"},
            ],
            evidence=[{
                "event_type": "fire",
                "source": "action_recognition",
                "timestamp_seconds": 43,
                "state": "present",
                "confidence": 0.82,
                "evidence_text": "Flames visible beside the road",
            }],
            actor="system",
            moment_id=moment_id,
        )


def test_api_lists_moments_for_video_and_filters_review_status(library_db, tmp_path):
    db_path, _, organized, _ = library_db
    moment = create_moment(db_path, tmp_path, organized)

    result = asyncio.run(server.library_list_video_moments(organized.id))
    assert [item["id"] for item in result["moments"]] == [moment.id]
    assert result["moments"][0]["review_status"] == "pending_review"
    assert result["moments"][0]["current_version"]["current_start_seconds"] == 39
    assert [item["category"] for item in result["moments"][0]["categories"]] == [
        "incidentes", "estradas"
    ]
    assert result["moments"][0]["evidence"][0]["details"] == {
        "evidence_text": "Flames visible beside the road"
    }

    approved = asyncio.run(server.library_approve_moment(
        moment.id, server.MomentReviewRequest(actor="reviewer")
    ))
    assert approved["moment"]["review_status"] == "approved"
    pending = asyncio.run(server.library_list_video_moments(
        organized.id, review_status="pending_review"
    ))
    assert pending["moments"] == []


def test_api_gets_moment_with_versions_evidence_and_audit_history(library_db, tmp_path):
    db_path, _, organized, _ = library_db
    moment = create_moment(db_path, tmp_path, organized)

    result = asyncio.run(server.library_get_moment(moment.id))
    detail = result["moment"]
    assert detail["id"] == moment.id
    assert detail["current_version"]["suggested_title"] == "Fogo na estrada"
    assert len(detail["versions"]) == 1
    assert [item["action"] for item in detail["history"]] == ["created"]
    assert detail["evidence"][0]["details"]["evidence_text"] == (
        "Flames visible beside the road"
    )


def test_api_revises_moment_as_new_version_and_preserves_audit(library_db, tmp_path):
    db_path, _, organized, _ = library_db
    moment = create_moment(db_path, tmp_path, organized)

    result = asyncio.run(server.library_revise_moment(
        moment.id,
        server.MomentRevisionRequest(
            actor="reviewer",
            start_seconds=38,
            end_seconds=56,
            title="Incêndio próximo à pista",
            categories=[
                {"category": "incidentes", "role": "primary"},
                {"category": "paisagens", "role": "secondary"},
            ],
        ),
    ))
    detail = result["moment"]
    assert detail["current_version"]["version_number"] == 2
    assert detail["current_version"]["current_start_seconds"] == 38
    assert detail["current_version"]["current_end_seconds"] == 56
    assert detail["current_version"]["suggested_start_seconds"] == 39
    assert detail["current_version"]["current_title"] == "Incêndio próximo à pista"
    assert [item["category"] for item in detail["categories"]] == [
        "incidentes", "paisagens"
    ]
    assert [item["action"] for item in detail["history"]] == ["created", "other"]
    assert detail["evidence"][0]["details"]["evidence_text"] == (
        "Flames visible beside the road"
    )


def test_api_rejects_moment_and_requires_explicit_reopen_before_edit(library_db, tmp_path):
    db_path, _, organized, _ = library_db
    moment = create_moment(db_path, tmp_path, organized)

    rejected = asyncio.run(server.library_reject_moment(
        moment.id, server.MomentReviewRequest(actor="reviewer")
    ))
    assert rejected["moment"]["review_status"] == "rejected"

    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.library_revise_moment(
            moment.id,
            server.MomentRevisionRequest(
                actor="reviewer", title="Não deveria editar"
            ),
        ))
    assert exc.value.status_code == 422

    reopened = asyncio.run(server.library_reopen_moment(
        moment.id, server.MomentReviewRequest(actor="reviewer")
    ))
    assert reopened["moment"]["review_status"] == "pending_review"
    edited = asyncio.run(server.library_revise_moment(
        moment.id,
        server.MomentRevisionRequest(
            actor="reviewer", title="Título após reabertura"
        ),
    ))
    assert edited["moment"]["current_version"]["current_title"] == (
        "Título após reabertura"
    )


def test_api_returns_404_for_moments_of_missing_video_and_missing_moment(library_db):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.library_list_video_moments("missing"))
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.library_get_moment("missing"))
    assert exc.value.status_code == 404


def test_api_returns_422_for_invalid_moment_review_filter(library_db):
    _, _, organized, _ = library_db
    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.library_list_video_moments(
            organized.id, review_status="unknown"
        ))
    assert exc.value.status_code == 422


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
