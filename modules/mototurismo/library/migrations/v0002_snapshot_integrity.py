"""Additional database guards for source fingerprints and snapshot records."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 2
NAME = "snapshot_integrity"

_STATEMENTS = (
    "DROP TRIGGER video_assets_active_snapshot_update_guard",
    """
    CREATE TRIGGER video_assets_active_snapshot_update_guard
    BEFORE UPDATE OF active_snapshot_id, content_fingerprint ON video_assets
    WHEN NEW.active_snapshot_id IS NOT NULL
      AND NOT EXISTS (
          SELECT 1
          FROM analysis_snapshots AS snapshot
          WHERE snapshot.id = NEW.active_snapshot_id
            AND snapshot.video_id = NEW.id
            AND snapshot.status = 'completed'
            AND snapshot.validation_state = 'validated'
            AND snapshot.payload_ref IS NOT NULL
            AND snapshot.content_checksum IS NOT NULL
            AND snapshot.source_fingerprint IS NEW.content_fingerprint
      )
    BEGIN
        SELECT RAISE(ABORT, 'active snapshot must be validated and match this video');
    END
    """,
    """
    CREATE TRIGGER video_assets_fingerprint_active_guard
    BEFORE UPDATE OF content_fingerprint ON video_assets
    WHEN NEW.content_fingerprint IS NOT OLD.content_fingerprint
      AND NEW.active_snapshot_id IS NOT NULL
    BEGIN
        SELECT RAISE(ABORT, 'clear the active snapshot before changing its fingerprint');
    END
    """,
    """
    CREATE TRIGGER video_assets_fingerprint_insert_guard
    BEFORE INSERT ON video_assets
    WHEN NEW.content_fingerprint IS NOT NULL
      AND length(trim(NEW.content_fingerprint)) = 0
    BEGIN
        SELECT RAISE(ABORT, 'content fingerprint must not be empty');
    END
    """,
    """
    CREATE TRIGGER video_assets_fingerprint_update_guard
    BEFORE UPDATE OF content_fingerprint ON video_assets
    WHEN NEW.content_fingerprint IS NOT NULL
      AND length(trim(NEW.content_fingerprint)) = 0
    BEGIN
        SELECT RAISE(ABORT, 'content fingerprint must not be empty');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_fingerprint_insert_guard
    BEFORE INSERT ON analysis_snapshots
    WHEN NEW.source_fingerprint IS NOT NULL
      AND length(trim(NEW.source_fingerprint)) = 0
    BEGIN
        SELECT RAISE(ABORT, 'snapshot source fingerprint must not be empty');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_fingerprint_update_guard
    BEFORE UPDATE OF source_fingerprint ON analysis_snapshots
    WHEN NEW.source_fingerprint IS NOT NULL
      AND length(trim(NEW.source_fingerprint)) = 0
    BEGIN
        SELECT RAISE(ABORT, 'snapshot source fingerprint must not be empty');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_checksum_insert_guard
    BEFORE INSERT ON analysis_snapshots
    WHEN NEW.content_checksum IS NOT NULL
      AND (
          length(NEW.content_checksum) <> 64
          OR NEW.content_checksum GLOB '*[^0-9a-f]*'
      )
    BEGIN
        SELECT RAISE(ABORT, 'snapshot checksum must be 64 lowercase hexadecimal characters');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_checksum_update_guard
    BEFORE UPDATE OF content_checksum ON analysis_snapshots
    WHEN NEW.content_checksum IS NOT NULL
      AND (
          length(NEW.content_checksum) <> 64
          OR NEW.content_checksum GLOB '*[^0-9a-f]*'
      )
    BEGIN
        SELECT RAISE(ABORT, 'snapshot checksum must be 64 lowercase hexadecimal characters');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_json_insert_guard
    BEFORE INSERT ON analysis_snapshots
    WHEN json_valid(NEW.parameters_json) <> 1
      OR json_valid(NEW.model_versions_json) <> 1
      OR json_valid(NEW.coverage_json) <> 1
    BEGIN
        SELECT RAISE(ABORT, 'snapshot metadata must contain valid JSON');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_json_update_guard
    BEFORE UPDATE OF parameters_json, model_versions_json, coverage_json
    ON analysis_snapshots
    WHEN json_valid(NEW.parameters_json) <> 1
      OR json_valid(NEW.model_versions_json) <> 1
      OR json_valid(NEW.coverage_json) <> 1
    BEGIN
        SELECT RAISE(ABORT, 'snapshot metadata must contain valid JSON');
    END
    """,
)


def checksum() -> str:
    """Stable checksum used to detect edits to an already-applied migration."""
    payload = "\n".join(statement.strip() for statement in _STATEMENTS).encode()
    return hashlib.sha256(payload).hexdigest()


def upgrade(connection: sqlite3.Connection) -> None:
    try:
        connection.execute("SELECT json_valid('{}')").fetchone()
    except sqlite3.OperationalError as exc:
        raise RuntimeError(
            "SQLite JSON functions are required for migration 2"
        ) from exc
    for statement in _STATEMENTS:
        connection.execute(statement)
