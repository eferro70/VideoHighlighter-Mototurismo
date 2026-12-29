"""Persistence operations for editorial moments."""

from __future__ import annotations

import math
import sqlite3
import uuid

from modules.mototurismo.library.database import transaction, utc_now
from modules.mototurismo.library.entities import LibraryMoment

_ALLOWED_ORIGINS = frozenset({"manual", "analysis", "import"})
_ALLOWED_STATUSES = frozenset({"active", "archived"})


def _moment(row: sqlite3.Row | None) -> LibraryMoment | None:
    return None if row is None else LibraryMoment(**dict(row))


def _time_value(value: object, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite non-negative number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be a finite non-negative number") from exc
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{field} must be a finite non-negative number")
    return number


def _optional_text(value: object, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string or None")
    cleaned = value.strip()
    return cleaned or None


class LibraryMomentRepository:
    """Create and query editorial moments without touching analysis snapshots."""

    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def create(
        self,
        video_id: str,
        *,
        category: str,
        start_seconds: float,
        end_seconds: float,
        title: str | None = None,
        description: str | None = None,
        origin: str = "manual",
        moment_id: str | None = None,
    ) -> LibraryMoment:
        if not isinstance(video_id, str) or not video_id.strip():
            raise ValueError("video_id must be a non-empty string")
        if not isinstance(category, str) or not category.strip():
            raise ValueError("category must be a non-empty string")
        category = category.strip()
        start = _time_value(start_seconds, "start_seconds")
        end = _time_value(end_seconds, "end_seconds")
        if end < start:
            raise ValueError("end_seconds must be greater than or equal to start_seconds")
        if origin not in _ALLOWED_ORIGINS:
            raise ValueError("origin must be manual, analysis, or import")
        if moment_id is not None and (
            not isinstance(moment_id, str) or not moment_id.strip()
        ):
            raise ValueError("moment_id must be a non-empty string")
        clean_title = _optional_text(title, "title")
        clean_description = _optional_text(description, "description")
        identifier = moment_id or str(uuid.uuid4())
        now = utc_now()

        with transaction(self.connection):
            video = self.connection.execute(
                "SELECT duration FROM video_assets WHERE id = ?", (video_id,)
            ).fetchone()
            if video is None:
                raise KeyError(f"Unknown video asset: {video_id}")
            duration = video["duration"]
            if duration is not None and end > duration:
                raise ValueError("moment interval exceeds video duration")
            self.connection.execute(
                """
                INSERT INTO library_moments(
                    id, video_id, category, title, description,
                    start_seconds, end_seconds, origin, status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                """,
                (
                    identifier, video_id, category, clean_title, clean_description,
                    start, end, origin, now, now,
                ),
            )

        result = self.get(identifier)
        if result is None:
            raise RuntimeError("Created moment could not be read back")
        return result


    def update(
        self,
        moment_id: str,
        *,
        category: str,
        start_seconds: float,
        end_seconds: float,
        title: str | None = None,
        description: str | None = None,
    ) -> LibraryMoment:
        """Update editorial metadata and interval without touching source media."""
        if not isinstance(category, str) or not category.strip():
            raise ValueError("category must be a non-empty string")
        category = category.strip()
        start = _time_value(start_seconds, "start_seconds")
        end = _time_value(end_seconds, "end_seconds")
        if end < start:
            raise ValueError("end_seconds must be greater than or equal to start_seconds")
        clean_title = _optional_text(title, "title")
        clean_description = _optional_text(description, "description")
        now = utc_now()

        with transaction(self.connection):
            current = self.connection.execute(
                "SELECT video_id FROM library_moments WHERE id = ?", (moment_id,)
            ).fetchone()
            if current is None:
                raise KeyError(f"Unknown library moment: {moment_id}")
            video = self.connection.execute(
                "SELECT duration FROM video_assets WHERE id = ?", (current["video_id"],)
            ).fetchone()
            duration = video["duration"] if video is not None else None
            if duration is not None and end > duration:
                raise ValueError("moment interval exceeds video duration")
            self.connection.execute(
                """
                UPDATE library_moments
                SET category = ?, title = ?, description = ?,
                    start_seconds = ?, end_seconds = ?, updated_at = ?
                WHERE id = ?
                """,
                (category, clean_title, clean_description, start, end, now, moment_id),
            )
        result = self.get(moment_id)
        if result is None:
            raise RuntimeError("Updated moment could not be read back")
        return result

    def set_status(self, moment_id: str, status: str) -> LibraryMoment:
        if status not in _ALLOWED_STATUSES:
            raise ValueError("status must be active or archived")
        with transaction(self.connection):
            cursor = self.connection.execute(
                "UPDATE library_moments SET status = ?, updated_at = ? WHERE id = ?",
                (status, utc_now(), moment_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"Unknown library moment: {moment_id}")
        result = self.get(moment_id)
        if result is None:
            raise RuntimeError("Updated moment could not be read back")
        return result

    def get(self, moment_id: str) -> LibraryMoment | None:
        row = self.connection.execute(
            "SELECT * FROM library_moments WHERE id = ?", (moment_id,)
        ).fetchone()
        return _moment(row)

    def list_for_video(
        self, video_id: str, *, include_archived: bool = False
    ) -> list[LibraryMoment]:
        query = "SELECT * FROM library_moments WHERE video_id = ?"
        if not include_archived:
            query += " AND status = 'active'"
        query += " ORDER BY start_seconds, end_seconds, id"
        rows = self.connection.execute(query, (video_id,)).fetchall()
        return [item for row in rows if (item := _moment(row)) is not None]
