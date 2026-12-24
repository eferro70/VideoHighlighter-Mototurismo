"""Initial Trip, VideoAsset, and immutable AnalysisSnapshot schema."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 1
NAME = "initial_library"

_STATEMENTS = (
    """
    CREATE TABLE trips (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL CHECK (length(trim(name)) > 0),
        date_start TEXT,
        date_end TEXT,
        notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        CHECK (date_start IS NULL OR date_end IS NULL OR date_start <= date_end)
    )
    """,
    """
    CREATE TABLE video_assets (
        id TEXT PRIMARY KEY,
        trip_id TEXT REFERENCES trips(id) ON DELETE RESTRICT,
        original_path TEXT NOT NULL CHECK (length(trim(original_path)) > 0),
        display_name TEXT NOT NULL CHECK (length(trim(display_name)) > 0),
        duration REAL CHECK (duration IS NULL OR duration >= 0),
        fps REAL CHECK (fps IS NULL OR fps > 0),
        width INTEGER CHECK (width IS NULL OR width > 0),
        height INTEGER CHECK (height IS NULL OR height > 0),
        file_size INTEGER CHECK (file_size IS NULL OR file_size >= 0),
        mtime_ns INTEGER CHECK (mtime_ns IS NULL OR mtime_ns >= 0),
        content_fingerprint TEXT,
        active_snapshot_id TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (active_snapshot_id, id)
            REFERENCES analysis_snapshots(id, video_id)
            DEFERRABLE INITIALLY DEFERRED
    )
    """,
    """
    CREATE TABLE analysis_snapshots (
        id TEXT PRIMARY KEY,
        video_id TEXT NOT NULL REFERENCES video_assets(id) ON DELETE RESTRICT,
        parent_snapshot_id TEXT,
        schema_version TEXT NOT NULL CHECK (length(trim(schema_version)) > 0),
        pipeline_version TEXT NOT NULL CHECK (length(trim(pipeline_version)) > 0),
        created_at TEXT NOT NULL,
        completed_at TEXT,
        source_fingerprint TEXT,
        analysis_key TEXT NOT NULL CHECK (length(trim(analysis_key)) > 0),
        parameters_json TEXT NOT NULL,
        model_versions_json TEXT NOT NULL,
        device TEXT NOT NULL DEFAULT 'CPU' CHECK (device = 'CPU'),
        coverage_json TEXT NOT NULL,
        payload_ref TEXT,
        content_checksum TEXT,
        status TEXT NOT NULL DEFAULT 'building'
            CHECK (status IN ('building', 'completed', 'failed')),
        validation_state TEXT NOT NULL DEFAULT 'pending'
            CHECK (validation_state IN ('pending', 'validated', 'failed')),
        validation_error TEXT,
        UNIQUE (id, video_id),
        CHECK (parent_snapshot_id IS NULL OR parent_snapshot_id <> id),
        CHECK (
            (status = 'building' AND validation_state = 'pending')
            OR (status = 'completed' AND validation_state = 'validated')
            OR (status = 'failed' AND validation_state = 'failed')
        ),
        FOREIGN KEY (parent_snapshot_id, video_id)
            REFERENCES analysis_snapshots(id, video_id)
            ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX idx_video_assets_trip_id ON video_assets(trip_id)
    """,
    """
    CREATE INDEX idx_video_assets_path ON video_assets(original_path)
    """,
    """
    CREATE INDEX idx_analysis_snapshots_video_created
        ON analysis_snapshots(video_id, created_at)
    """,
    """
    CREATE TRIGGER analysis_snapshots_insert_building_only
    BEFORE INSERT ON analysis_snapshots
    WHEN NEW.status <> 'building' OR NEW.validation_state <> 'pending'
    BEGIN
        SELECT RAISE(ABORT, 'snapshots must be created in building state');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_completed_immutable
    BEFORE UPDATE ON analysis_snapshots
    WHEN OLD.status = 'completed'
    BEGIN
        SELECT RAISE(ABORT, 'completed analysis snapshots are immutable');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_completed_no_delete
    BEFORE DELETE ON analysis_snapshots
    WHEN OLD.status = 'completed'
    BEGIN
        SELECT RAISE(ABORT, 'completed analysis snapshots cannot be deleted');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_transition_guard
    BEFORE UPDATE OF status, validation_state ON analysis_snapshots
    WHEN OLD.status <> 'building'
      OR NOT (
          (NEW.status = 'completed'
           AND NEW.validation_state = 'validated'
           AND NEW.payload_ref IS NOT NULL
           AND length(trim(NEW.payload_ref)) > 0
           AND NEW.content_checksum IS NOT NULL
           AND length(NEW.content_checksum) = 64
           AND NEW.completed_at IS NOT NULL)
          OR (NEW.status = 'failed' AND NEW.validation_state = 'failed')
      )
    BEGIN
        SELECT RAISE(ABORT, 'invalid analysis snapshot state transition');
    END
    """,
    """
    CREATE TRIGGER video_assets_active_snapshot_insert_guard
    BEFORE INSERT ON video_assets
    WHEN NEW.active_snapshot_id IS NOT NULL
    BEGIN
        SELECT RAISE(ABORT, 'a new video asset cannot start with an active snapshot');
    END
    """,
    """
    CREATE TRIGGER video_assets_active_snapshot_update_guard
    BEFORE UPDATE OF active_snapshot_id ON video_assets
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
      )
    BEGIN
        SELECT RAISE(ABORT, 'active snapshot must be validated and belong to this video');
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
