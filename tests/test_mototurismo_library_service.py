from modules.mototurismo.library.database import (
    connect_database,
    connect_database_readonly,
)
from modules.mototurismo.library.repositories.trips import TripRepository
from modules.mototurismo.library.repositories.video_assets import (
    VideoAssetRepository,
)
from modules.mototurismo.library.service import LibraryService


def test_library_service_lists_trips_and_gets_trip(tmp_path):
    db_path = tmp_path / "library.sqlite3"

    with connect_database(db_path) as connection:
        trips = TripRepository(connection)
        created = trips.create(
            "Viagem de teste",
            date_start="2026-12-01",
            date_end="2026-12-02",
        )

    with connect_database_readonly(db_path) as connection:
        service = LibraryService(connection)

        assert service.list_trips() == [created]
        assert service.get_trip(created.id) == created
        assert service.get_trip("missing") is None


def test_library_service_lists_videos_by_trip(tmp_path):
    db_path = tmp_path / "library.sqlite3"

    with connect_database(db_path) as connection:
        trip = TripRepository(connection).create("Viagem")
        videos = VideoAssetRepository(connection)
        first = videos.create("originais/video-b.mp4", trip_id=trip.id)
        second = videos.create("originais/video-a.mp4", trip_id=trip.id)
        videos.create("originais/sem-viagem.mp4")

    with connect_database_readonly(db_path) as connection:
        service = LibraryService(connection)

        assert service.list_trip_videos(trip.id) == [second, first]


def test_library_service_lists_all_videos_across_trip_associations(tmp_path):
    db_path = tmp_path / "library.sqlite3"

    with connect_database(db_path) as connection:
        trip = TripRepository(connection).create("Viagem")
        videos = VideoAssetRepository(connection)
        organized = videos.create("originais/organizado.mp4", trip_id=trip.id)
        unorganized = videos.create("originais/solto.mp4")

    with connect_database_readonly(db_path) as connection:
        service = LibraryService(connection)
        assert service.list_all_videos() == sorted(
            [organized, unorganized],
            key=lambda video: (video.original_path, video.id),
        )


def test_library_service_lists_unorganized_videos(tmp_path):
    db_path = tmp_path / "library.sqlite3"

    with connect_database(db_path) as connection:
        trip = TripRepository(connection).create("Viagem")
        videos = VideoAssetRepository(connection)
        videos.create("originais/organizado.mp4", trip_id=trip.id)
        second = videos.create("originais/video-b.mp4")
        first = videos.create("originais/video-a.mp4")

    with connect_database_readonly(db_path) as connection:
        service = LibraryService(connection)

        assert service.list_unorganized_videos() == [first, second]


def test_library_service_returns_empty_lists_for_empty_database(tmp_path):
    db_path = tmp_path / "library.sqlite3"

    with connect_database(db_path):
        pass

    with connect_database_readonly(db_path) as connection:
        service = LibraryService(connection)

        assert service.list_trips() == []
        assert service.list_unorganized_videos() == []


def test_library_service_connection_rejects_writes(tmp_path):
    db_path = tmp_path / "library.sqlite3"

    with connect_database(db_path):
        pass

    with connect_database_readonly(db_path) as connection:
        service = LibraryService(connection)

        assert service.connection.execute(
            "PRAGMA query_only"
        ).fetchone()[0] == 1

        try:
            service.connection.execute(
                "INSERT INTO trips(id, name, notes, created_at, updated_at) "
                "VALUES ('forbidden', 'Teste', '', 'now', 'now')"
            )
        except Exception as exc:
            assert "readonly" in str(exc).lower() or "read-only" in str(exc).lower()
        else:
            raise AssertionError("A conexão permitiu uma escrita indevida")
