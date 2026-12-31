"""Persistence operations for references to original video files."""

from __future__ import annotations

import math
import os
import sqlite3
import uuid
from pathlib import Path

from modules.mototurismo.library.database import transaction, utc_now
from modules.mototurismo.library.entities import VideoAsset


def _video_asset(row: sqlite3.Row | None) -> VideoAsset | None:
    if row is None:
        return None
    return VideoAsset(**dict(row))


def _optional_float(value: float | None, field: str, *, positive: bool = False):
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a number, not a boolean")
    number = float(value)
    if not math.isfinite(number) or (number <= 0 if positive else number < 0):
        relation = "positive" if positive else "non-negative"
        raise ValueError(f"{field} must be finite and {relation}")
    return number


def _optional_int(value: int | None, field: str, *, positive: bool = False):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    invalid = value <= 0 if positive else value < 0
    if invalid:
        relation = "positive" if positive else "non-negative"
        raise ValueError(f"{field} must be {relation}")
    return value


def _normalise_original_path(path: str | os.PathLike[str]) -> str:
    raw = os.fsdecode(os.fspath(path)).strip()
    if not raw:
        raise ValueError("Original video path must not be empty")
    return os.path.abspath(os.path.expanduser(raw))


def _optional_fingerprint(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("content_fingerprint must be a string or None")
    value = value.strip()
    if not value:
        raise ValueError("content_fingerprint must not be empty")
    return value


class VideoAssetRepository:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def create(
        self,
        original_path: str | os.PathLike[str],
        *,
        trip_id: str | None = None,
        display_name: str | None = None,
        duration: float | None = None,
        fps: float | None = None,
        width: int | None = None,
        height: int | None = None,
        file_size: int | None = None,
        mtime_ns: int | None = None,
        content_fingerprint: str | None = None,
        video_id: str | None = None,
    ) -> VideoAsset:
        path = _normalise_original_path(original_path)
        if display_name is not None and not isinstance(display_name, str):
            raise ValueError("Video display name must be a string or None")
        name = (display_name or Path(path).name).strip()
        if not name:
            raise ValueError("Video display name must not be empty")
        content_fingerprint = _optional_fingerprint(content_fingerprint)
        now = utc_now()
        identifier = video_id or str(uuid.uuid4())
        with transaction(self.connection):
            self.connection.execute(
                """
                INSERT INTO video_assets(
                    id, trip_id, original_path, display_name, duration, fps,
                    width, height, file_size, mtime_ns, content_fingerprint,
                    active_snapshot_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                """,
                (
                    identifier,
                    trip_id,
                    path,
                    name,
                    _optional_float(duration, "duration"),
                    _optional_float(fps, "fps", positive=True),
                    _optional_int(width, "width", positive=True),
                    _optional_int(height, "height", positive=True),
                    _optional_int(file_size, "file_size"),
                    _optional_int(mtime_ns, "mtime_ns"),
                    content_fingerprint,
                    now,
                    now,
                ),
            )
        asset = self.get(identifier)
        if asset is None:
            raise RuntimeError("Created video asset could not be read back")
        return asset

    def get(self, video_id: str) -> VideoAsset | None:
        row = self.connection.execute(
            "SELECT * FROM video_assets WHERE id = ?", (video_id,)
        ).fetchone()
        return _video_asset(row)

    def list_for_trip(self, trip_id: str) -> list[VideoAsset]:
        rows = self.connection.execute(
            """
            SELECT * FROM video_assets
            WHERE trip_id = ?
            ORDER BY original_path, id
            """,
            (trip_id,),
        ).fetchall()
        return [
            asset for row in rows
            if (asset := _video_asset(row)) is not None
        ]

    def list_all(self) -> list[VideoAsset]:
        """List every registered original video, regardless of trip association."""
        rows = self.connection.execute(
            """
            SELECT * FROM video_assets
            ORDER BY original_path, id
            """
        ).fetchall()
        return [
            asset
            for row in rows
            if (asset := _video_asset(row)) is not None
        ]

    def list_unorganized(self) -> list[VideoAsset]:
        rows = self.connection.execute(
            """
            SELECT *
            FROM video_assets
            WHERE trip_id IS NULL
            ORDER BY original_path, id
            """
        ).fetchall()
        return [
            asset
            for row in rows
            if (asset := _video_asset(row)) is not None
        ]

    def relink(
        self,
        video_id: str,
        original_path: str | os.PathLike[str],
        *,
        content_fingerprint: str | None = None,
    ) -> VideoAsset:
        path = _normalise_original_path(original_path)
        content_fingerprint = _optional_fingerprint(content_fingerprint)
        with transaction(self.connection):
            cursor = self.connection.execute(
                """
                UPDATE video_assets
                SET original_path = ?, content_fingerprint = ?,
                    active_snapshot_id = CASE
                        WHEN content_fingerprint IS NOT NULL
                         AND ? IS NOT NULL
                         AND content_fingerprint = ?
                        THEN active_snapshot_id
                        ELSE NULL
                    END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    path,
                    content_fingerprint,
                    content_fingerprint,
                    content_fingerprint,
                    utc_now(),
                    video_id,
                ),
            )
            if cursor.rowcount != 1:
                raise KeyError(f"Unknown video asset: {video_id}")
        asset = self.get(video_id)
        if asset is None:
            raise RuntimeError("Relinked video asset could not be read back")
        return asset
