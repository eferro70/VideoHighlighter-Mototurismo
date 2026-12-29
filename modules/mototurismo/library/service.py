"""Read-only queries for the Mototurismo library."""

import sqlite3
from typing import Any

from modules.mototurismo.library.entities import LibraryMoment, Trip, VideoAsset
from modules.mototurismo.library.repositories.analysis_snapshots import (
    AnalysisSnapshotRepository,
)
from modules.mototurismo.library.repositories.moments import LibraryMomentRepository\nfrom modules.mototurismo.library.repositories.trips import TripRepository
from modules.mototurismo.library.repositories.video_assets import (
    VideoAssetRepository,
)


class LibraryService:
    """Expose read-only library queries."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection
        self.trips = TripRepository(connection)
        self.videos = VideoAssetRepository(connection)
        self.snapshots = AnalysisSnapshotRepository(connection)\n        self.moments = LibraryMomentRepository(connection)

    def list_trips(self) -> list[Trip]:
        return self.trips.list()

    def get_trip(self, trip_id: str) -> Trip | None:
        return self.trips.get(trip_id)

    def list_trip_videos(self, trip_id: str) -> list[VideoAsset]:
        return self.videos.list_for_trip(trip_id)

    def list_all_videos(self) -> list[VideoAsset]:
        return self.videos.list_all()

    def list_unorganized_videos(self) -> list[VideoAsset]:
        return self.videos.list_unorganized()

    def get_video_details(self, video_id: str) -> dict[str, Any] | None:
        video = self.videos.get(video_id)
        if video is None:
            return None

        status, snapshot, payload = self.snapshots.read_active_payload(video)

        return {
            "video": video,
            "analysis_status": status,
            "snapshot": snapshot,
            "analysis_payload": payload,
        }

    def list_video_moments(
        self, video_id: str, *, include_archived: bool = False
    ) -> list[LibraryMoment]:
        if self.videos.get(video_id) is None:
            return []
        return self.moments.list_for_video(
            video_id, include_archived=include_archived
        )

    def get_moment(self, moment_id: str) -> LibraryMoment | None:
        return self.moments.get(moment_id)
