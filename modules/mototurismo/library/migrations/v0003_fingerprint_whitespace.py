"""Reject whitespace-only fingerprints across SQLite whitespace characters."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 3
NAME = "fingerprint_whitespace"

_STATEMENTS = (
    "DROP TRIGGER video_assets_fingerprint_insert_guard",
    "DROP TRIGGER video_assets_fingerprint_update_guard",
    "DROP TRIGGER analysis_snapshots_fingerprint_insert_guard",
    "DROP TRIGGER analysis_snapshots_fingerprint_update_guard",
    """
    CREATE TRIGGER video_assets_fingerprint_insert_guard
    BEFORE INSERT ON video_assets
    WHEN NEW.content_fingerprint IS NOT NULL
      AND length(trim(
          NEW.content_fingerprint,
          ' ' || char(9) || char(10) || char(11) || char(12) || char(13)
      )) = 0
    BEGIN
        SELECT RAISE(ABORT, 'content fingerprint must not be empty');
    END
    """,
    """
    CREATE TRIGGER video_assets_fingerprint_update_guard
    BEFORE UPDATE OF content_fingerprint ON video_assets
    WHEN NEW.content_fingerprint IS NOT NULL
      AND length(trim(
          NEW.content_fingerprint,
          ' ' || char(9) || char(10) || char(11) || char(12) || char(13)
      )) = 0
    BEGIN
        SELECT RAISE(ABORT, 'content fingerprint must not be empty');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_fingerprint_insert_guard
    BEFORE INSERT ON analysis_snapshots
    WHEN NEW.source_fingerprint IS NOT NULL
      AND length(trim(
          NEW.source_fingerprint,
          ' ' || char(9) || char(10) || char(11) || char(12) || char(13)
      )) = 0
    BEGIN
        SELECT RAISE(ABORT, 'snapshot source fingerprint must not be empty');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_fingerprint_update_guard
    BEFORE UPDATE OF source_fingerprint ON analysis_snapshots
    WHEN NEW.source_fingerprint IS NOT NULL
      AND length(trim(
          NEW.source_fingerprint,
          ' ' || char(9) || char(10) || char(11) || char(12) || char(13)
      )) = 0
    BEGIN
        SELECT RAISE(ABORT, 'snapshot source fingerprint must not be empty');
    END
    """,
)


def checksum() -> str:
    """Stable checksum used to detect edits to an already-applied migration."""
    payload = "\n".join(statement.strip() for statement in _STATEMENTS).encode()
    return hashlib.sha256(payload).hexdigest()


def upgrade(connection: sqlite3.Connection) -> None:
    for statement in _STATEMENTS:
        connection.execute(statement)
