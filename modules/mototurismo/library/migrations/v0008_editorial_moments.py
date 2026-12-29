"""Add editorial moments independently from immutable analysis snapshots."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 8
NAME = "editorial_library_moments"

_STATEMENTS = (
    """
    CREATE TABLE library_moments (
        id TEXT PRIMARY KEY,
        video_id TEXT NOT NULL REFERENCES video_assets(id) ON DELETE RESTRICT,
        category TEXT NOT NULL CHECK (length(trim(category)) > 0),
        title TEXT,
        description TEXT,
        start_seconds REAL NOT NULL CHECK (start_seconds >= 0),
        end_seconds REAL NOT NULL CHECK (end_seconds >= start_seconds),
        origin TEXT NOT NULL DEFAULT 'manual'
            CHECK (origin IN ('manual', 'analysis', 'import')),
        status TEXT NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'archived')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX idx_library_moments_video_status_time
        ON library_moments(video_id, status, start_seconds, id)
    """,
    """
    CREATE TRIGGER library_moments_duration_insert_guard
    BEFORE INSERT ON library_moments
    WHEN (SELECT duration FROM video_assets WHERE id = NEW.video_id) IS NOT NULL
      AND NEW.end_seconds > (
          SELECT duration FROM video_assets WHERE id = NEW.video_id
      )
    BEGIN
        SELECT RAISE(ABORT, 'moment interval exceeds video duration');
    END
    """,
    """
    CREATE TRIGGER library_moments_duration_update_guard
    BEFORE UPDATE OF video_id, start_seconds, end_seconds ON library_moments
    WHEN (SELECT duration FROM video_assets WHERE id = NEW.video_id) IS NOT NULL
      AND NEW.end_seconds > (
          SELECT duration FROM video_assets WHERE id = NEW.video_id
      )
    BEGIN
        SELECT RAISE(ABORT, 'moment interval exceeds video duration');
    END
    """,
)

def checksum() -> str:
    payload = "\n".join(statement.strip() for statement in _STATEMENTS).encode()
    return hashlib.sha256(payload).hexdigest()

def upgrade(connection: sqlite3.Connection) -> None:
    for statement in _STATEMENTS:
        connection.execute(statement)
