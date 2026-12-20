"""Persistence operations for trips."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import date

from modules.mototurismo.library.database import transaction, utc_now
from modules.mototurismo.library.entities import Trip


def _trip(row: sqlite3.Row | None) -> Trip | None:
    if row is None:
        return None
    return Trip(**dict(row))


def _required_text(value: object, field: str, *, strip: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    result = value.strip() if strip else value
    if not result.strip():
        raise ValueError(f"{field} must not be empty")
    return result


def _optional_iso_date(value: object, field: str) -> str | None:
    """Validate an optional calendar date in the exact YYYY-MM-DD format."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string or None")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} must use a valid ISO YYYY-MM-DD date") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"{field} must use a valid ISO YYYY-MM-DD date")
    return value


def _notes_text(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Trip notes must be a string")
    return value


class TripRepository:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def create(
        self,
        name: str,
        *,
        date_start: str | None = None,
        date_end: str | None = None,
        notes: str = "",
        trip_id: str | None = None,
    ) -> Trip:
        clean_name = _required_text(name, "Trip name", strip=True)
        clean_notes = _notes_text(notes)
        clean_date_start = _optional_iso_date(date_start, "Trip start date")
        clean_date_end = _optional_iso_date(date_end, "Trip end date")
        if trip_id is not None:
            trip_id = _required_text(trip_id, "Trip ID", strip=True)
        now = utc_now()
        identifier = trip_id or str(uuid.uuid4())
        with transaction(self.connection):
            self.connection.execute(
                """
                INSERT INTO trips(
                    id, name, date_start, date_end, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    identifier,
                    clean_name,
                    clean_date_start,
                    clean_date_end,
                    clean_notes,
                    now,
                    now,
                ),
            )
        trip = self.get(identifier)
        if trip is None:
            raise RuntimeError("Created trip could not be read back")
        return trip

    def get(self, trip_id: str) -> Trip | None:
        row = self.connection.execute(
            "SELECT * FROM trips WHERE id = ?", (trip_id,)
        ).fetchone()
        return _trip(row)

    def list(self) -> list[Trip]:
        rows = self.connection.execute(
            "SELECT * FROM trips ORDER BY date_start, name, id"
        ).fetchall()
        return [trip for row in rows if (trip := _trip(row)) is not None]

    def update(
        self,
        trip_id: str,
        *,
        name: str,
        date_start: str | None,
        date_end: str | None,
        notes: str,
    ) -> Trip:
        clean_name = _required_text(name, "Trip name", strip=True)
        clean_notes = _notes_text(notes)
        clean_date_start = _optional_iso_date(date_start, "Trip start date")
        clean_date_end = _optional_iso_date(date_end, "Trip end date")
        with transaction(self.connection):
            cursor = self.connection.execute(
                """
                UPDATE trips
                SET name = ?, date_start = ?, date_end = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    clean_name,
                    clean_date_start,
                    clean_date_end,
                    clean_notes,
                    utc_now(),
                    trip_id,
                ),
            )
            if cursor.rowcount != 1:
                raise KeyError(f"Unknown trip: {trip_id}")
        trip = self.get(trip_id)
        if trip is None:
            raise RuntimeError("Updated trip could not be read back")
        return trip

    def delete(self, trip_id: str) -> None:
        with transaction(self.connection):
            cursor = self.connection.execute(
                "DELETE FROM trips WHERE id = ?", (trip_id,)
            )
            if cursor.rowcount != 1:
                raise KeyError(f"Unknown trip: {trip_id}")
