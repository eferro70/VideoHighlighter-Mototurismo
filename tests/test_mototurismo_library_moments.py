import asyncio

import pytest
from fastapi import HTTPException

import sidecar.server as server
from modules.mototurismo.library.database import connect_database, connect_database_readonly
from modules.mototurismo.library.migrations import MIGRATIONS
from modules.mototurismo.library.repositories.moments import LibraryMomentRepository
from modules.mototurismo.library.repositories.trips import TripRepository
from modules.mototurismo.library.repositories.video_assets import VideoAssetRepository


def _database(tmp_path, *, duration=20.0):
    path = tmp_path / "library.sqlite3"
    with connect_database(path) as connection:
        trip = TripRepository(connection).create("Viagem")
        video = VideoAssetRepository(connection).create(
            "originais/trecho.mp4", trip_id=trip.id, duration=duration,
            video_id="video-1",
        )
    return path, trip, video


def test_manual_moment_is_persisted_without_analysis_snapshot(tmp_path):
    path, _, video = _database(tmp_path)
    with connect_database(path) as connection:
        moment = LibraryMomentRepository(connection).create(
            video.id, category="paisagens", start_seconds=2, end_seconds=8,
            title="Serra", description="Vista da estrada",
        )
        assert moment.origin == "manual"
        assert moment.status == "active"
        assert moment.start_seconds == 2
        assert connection.execute(
            "SELECT COUNT(*) FROM analysis_snapshots"
        ).fetchone()[0] == 0

    with connect_database_readonly(path) as connection:
        assert LibraryMomentRepository(connection).get(moment.id) == moment
        assert LibraryMomentRepository(connection).list_for_video(video.id) == [moment]


@pytest.mark.parametrize(
    "start,end",
    [(-1, 2), (2, -1), (3, 2), (0, 20.01), (float("nan"), 1), (0, float("inf"))],
)
def test_moment_rejects_invalid_intervals(tmp_path, start, end):
    path, _, video = _database(tmp_path)
    with connect_database(path) as connection:
        with pytest.raises(ValueError):
            LibraryMomentRepository(connection).create(
                video.id, category="estradas",
                start_seconds=start, end_seconds=end,
            )


def test_moment_rejects_boolean_timestamps(tmp_path):
    path, _, video = _database(tmp_path)
    with connect_database(path) as connection:
        with pytest.raises(ValueError, match="finite non-negative"):
            LibraryMomentRepository(connection).create(
                video.id, category="estradas",
                start_seconds=True, end_seconds=2,
            )


def test_moment_rejects_missing_video(tmp_path):
    path, _, _ = _database(tmp_path)
    with connect_database(path) as connection:
        with pytest.raises(KeyError, match="Unknown video asset"):
            LibraryMomentRepository(connection).create(
                "missing", category="estradas",
                start_seconds=0, end_seconds=1,
            )


def test_moment_category_is_required_and_origin_is_constrained(tmp_path):
    path, _, video = _database(tmp_path)
    with connect_database(path) as connection:
        repository = LibraryMomentRepository(connection)
        with pytest.raises(ValueError, match="category"):
            repository.create(video.id, category=" ", start_seconds=0, end_seconds=1)
        with pytest.raises(ValueError, match="origin"):
            repository.create(
                video.id, category="estradas", start_seconds=0, end_seconds=1,
                origin="automatic-guess",
            )


def test_moment_foreign_key_prevents_missing_video_reference(tmp_path):
    path, _, _ = _database(tmp_path)
    with connect_database(path) as connection:
        with pytest.raises(KeyError):
            LibraryMomentRepository(connection).create(
                "not-a-video", category="estradas",
                start_seconds=0, end_seconds=1,
            )
        assert connection.execute(
            "SELECT COUNT(*) FROM library_moments"
        ).fetchone()[0] == 0


def test_database_upgrade_from_previous_schema_preserves_library_records(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    import sqlite3

    connection = sqlite3.connect(path, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute(
        """
        CREATE TABLE schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            checksum TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )
    for migration in MIGRATIONS[:-1]:
        migration.upgrade(connection)
        connection.execute(
            "INSERT INTO schema_migrations(version, name, checksum, applied_at) "
            "VALUES (?, ?, ?, 'test')",
            (migration.VERSION, migration.NAME, migration.checksum()),
        )
    trip = TripRepository(connection).create("Legado")
    video = VideoAssetRepository(connection).create(
        "originais/legado.mp4", trip_id=trip.id, video_id="legacy-video"
    )
    connection.close()

    with connect_database(path) as upgraded:
        assert upgraded.execute(
            "SELECT name FROM trips WHERE id = ?", (trip.id,)
        ).fetchone()["name"] == "Legado"
        assert upgraded.execute(
            "SELECT original_path FROM video_assets WHERE id = ?", (video.id,)
        ).fetchone()["original_path"] == video.original_path
        assert upgraded.execute(
            "SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1"
        ).fetchone()["version"] == 8
        assert upgraded.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.fixture
def api_library_db(tmp_path, monkeypatch):
    path, trip, video = _database(tmp_path)
    monkeypatch.setattr(server, "database_path", lambda: path)
    return video


def test_api_creates_and_lists_manual_moments(api_library_db):
    video = api_library_db
    created = asyncio.run(server.library_create_moment(
        video.id,
        server.LibraryMomentRequest(
            category="paisagens", start_seconds=1, end_seconds=4, title="Mirante"
        ),
    ))
    listed = asyncio.run(server.library_list_video_moments(video.id))
    assert listed["moments"] == [created["moment"]]
    assert created["moment"]["origin"] == "manual"


def test_api_rejects_invalid_moment_interval(api_library_db):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.library_create_moment(
            api_library_db.id,
            server.LibraryMomentRequest(
                category="paisagens", start_seconds=8, end_seconds=4
            ),
        ))
    assert exc.value.status_code == 422


def test_api_returns_404_for_missing_video_moment_list(api_library_db):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.library_list_video_moments("missing"))
    assert exc.value.status_code == 404


def test_api_streams_original_video_with_byte_range(api_library_db, tmp_path):
    video = api_library_db
    original = tmp_path / "original.mp4"
    original.write_bytes(b"0123456789")
    with connect_database(server.database_path()) as connection:
        connection.execute(
            "UPDATE video_assets SET original_path = ? WHERE id = ?",
            (str(original), video.id),
        )

    from starlette.requests import Request

    request = Request({
        "type": "http",
        "method": "GET",
        "path": f"/library/videos/{video.id}/stream",
        "headers": [(b"range", b"bytes=2-5")],
        "query_string": b"",
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
        "scheme": "http",
    })
    response = asyncio.run(server.library_stream_video(video.id, request))

    async def read_body():
        return b"".join([chunk async for chunk in response.body_iterator])

    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 2-5/10"
    assert response.headers["accept-ranges"] == "bytes"
    assert asyncio.run(read_body()) == b"2345"


def test_api_stream_returns_404_for_missing_original(api_library_db):
    from starlette.requests import Request

    request = Request({
        "type": "http",
        "method": "GET",
        "path": f"/library/videos/{api_library_db.id}/stream",
        "headers": [],
        "query_string": b"",
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
        "scheme": "http",
    })
    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.library_stream_video(api_library_db.id, request))
    assert exc.value.status_code == 404


def test_moment_can_be_edited_and_archived_then_restored(tmp_path):
    path, _, video = _database(tmp_path)
    with connect_database(path) as connection:
        repository = LibraryMomentRepository(connection)
        created = repository.create(
            video.id, category="paisagens", start_seconds=1, end_seconds=4,
            title="Antes",
        )
        edited = repository.update(
            created.id, category="curvas", start_seconds=3, end_seconds=7,
            title="Depois", description="Trecho corrigido",
        )
        assert edited.category == "curvas"
        assert edited.title == "Depois"
        assert edited.description == "Trecho corrigido"
        assert edited.start_seconds == 3
        assert edited.end_seconds == 7
        assert edited.status == "active"

        archived = repository.set_status(created.id, "archived")
        assert archived.status == "archived"
        assert repository.list_for_video(video.id) == []
        assert repository.list_for_video(video.id, include_archived=True) == [archived]

        restored = repository.set_status(created.id, "active")
        assert restored.status == "active"
        assert repository.list_for_video(video.id) == [restored]


def test_moment_update_rejects_interval_beyond_video_duration(tmp_path):
    path, _, video = _database(tmp_path, duration=10)
    with connect_database(path) as connection:
        repository = LibraryMomentRepository(connection)
        moment = repository.create(
            video.id, category="estradas", start_seconds=1, end_seconds=3
        )
        with pytest.raises(ValueError, match="exceeds video duration"):
            repository.update(
                moment.id, category="estradas", start_seconds=2, end_seconds=11
            )
        assert repository.get(moment.id).end_seconds == 3


def test_moment_update_and_status_api(api_library_db):
    video = api_library_db
    created = asyncio.run(server.library_create_moment(
        video.id,
        server.LibraryMomentRequest(
            category="paisagens", start_seconds=1, end_seconds=4, title="Original"
        ),
    ))["moment"]
    updated = asyncio.run(server.library_update_moment(
        created["id"],
        server.UpdateLibraryMomentRequest(
            category="curvas", start_seconds=2, end_seconds=6, title="Editado"
        ),
    ))["moment"]
    assert updated["title"] == "Editado"
    assert updated["category"] == "curvas"

    archived = asyncio.run(server.library_set_moment_status(created["id"], "archive"))["moment"]
    assert archived["status"] == "archived"
    active_list = asyncio.run(server.library_list_video_moments(video.id))
    all_list = asyncio.run(server.library_list_video_moments(video.id, include_archived=True))
    assert active_list["moments"] == []
    assert all_list["moments"][0]["status"] == "archived"

    restored = asyncio.run(server.library_set_moment_status(created["id"], "restore"))["moment"]
    assert restored["status"] == "active"
