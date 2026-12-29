"""Persist editable Mototurismo moment candidates and their audit history."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 8
NAME = "moment_candidates"

_STATEMENTS = (
    """
    CREATE TABLE moments (
        id TEXT PRIMARY KEY CHECK (length(trim(id)) > 0),
        video_id TEXT NOT NULL REFERENCES video_assets(id) ON DELETE RESTRICT,
        current_version_id TEXT,
        review_status TEXT NOT NULL DEFAULT 'pending_review'
            CHECK (review_status IN ('pending_review', 'approved', 'rejected')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (id, video_id),
        FOREIGN KEY (current_version_id, id)
            REFERENCES moment_versions(id, moment_id)
            DEFERRABLE INITIALLY DEFERRED
    )
    """,
    """
    CREATE TABLE moment_versions (
        id TEXT PRIMARY KEY CHECK (length(trim(id)) > 0),
        moment_id TEXT NOT NULL,
        video_id TEXT NOT NULL,
        snapshot_id TEXT NOT NULL,
        version_number INTEGER NOT NULL CHECK (version_number > 0),
        observed_start_seconds REAL NOT NULL CHECK (observed_start_seconds >= 0),
        observed_end_seconds REAL NOT NULL CHECK (observed_end_seconds > observed_start_seconds),
        suggested_start_seconds REAL NOT NULL CHECK (suggested_start_seconds >= 0),
        suggested_end_seconds REAL NOT NULL CHECK (suggested_end_seconds > suggested_start_seconds),
        current_start_seconds REAL NOT NULL CHECK (current_start_seconds >= 0),
        current_end_seconds REAL NOT NULL CHECK (current_end_seconds > current_start_seconds),
        suggested_title TEXT NOT NULL CHECK (length(trim(suggested_title)) > 0),
        current_title TEXT NOT NULL CHECK (length(trim(current_title)) > 0),
        detector_confidence REAL CHECK (
            detector_confidence IS NULL OR detector_confidence BETWEEN 0 AND 1
        ),
        evidence_strength REAL CHECK (
            evidence_strength IS NULL OR evidence_strength BETWEEN 0 AND 1
        ),
        confidence_band TEXT NOT NULL
            CHECK (confidence_band IN ('high', 'intermediate', 'low')),
        created_at TEXT NOT NULL,
        UNIQUE (moment_id, version_number),
        UNIQUE (id, moment_id),
        UNIQUE (id, snapshot_id),
        FOREIGN KEY (moment_id, video_id)
            REFERENCES moments(id, video_id) ON DELETE RESTRICT,
        FOREIGN KEY (snapshot_id, video_id)
            REFERENCES analysis_snapshots(id, video_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE moment_evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        moment_version_id TEXT NOT NULL,
        snapshot_id TEXT NOT NULL,
        event_type TEXT NOT NULL CHECK (length(trim(event_type)) > 0),
        source TEXT NOT NULL CHECK (length(trim(source)) > 0),
        timestamp_seconds REAL NOT NULL CHECK (timestamp_seconds >= 0),
        state TEXT NOT NULL
            CHECK (state IN ('present', 'occluded', 'absent', 'unknown')),
        confidence REAL CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
        FOREIGN KEY (moment_version_id, snapshot_id)
            REFERENCES moment_versions(id, snapshot_id) ON DELETE RESTRICT,
        UNIQUE (moment_version_id, event_type, source, timestamp_seconds, state)
    )
    """,
    """
    CREATE TABLE moment_categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        moment_version_id TEXT NOT NULL
            REFERENCES moment_versions(id) ON DELETE RESTRICT,
        category TEXT NOT NULL CHECK (length(trim(category)) > 0),
        role TEXT NOT NULL CHECK (role IN ('primary', 'secondary')),
        UNIQUE (moment_version_id, category)
    )
    """,
    """
    CREATE UNIQUE INDEX idx_moment_categories_one_primary
        ON moment_categories(moment_version_id) WHERE role = 'primary'
    """,
    """
    CREATE TABLE moment_revision_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        moment_id TEXT NOT NULL REFERENCES moments(id) ON DELETE RESTRICT,
        moment_version_id TEXT,
        action TEXT NOT NULL
            CHECK (action IN (
                'created', 'interval', 'category', 'title',
                'approved', 'rejected', 'reopened', 'reanalysis', 'other'
            )),
        before_json TEXT CHECK (
            before_json IS NULL OR
            (json_valid(before_json) AND json_type(before_json) = 'object')
        ),
        after_json TEXT CHECK (
            after_json IS NULL OR
            (json_valid(after_json) AND json_type(after_json) = 'object')
        ),
        actor TEXT NOT NULL CHECK (length(trim(actor)) > 0),
        created_at TEXT NOT NULL,
        FOREIGN KEY (moment_version_id, moment_id)
            REFERENCES moment_versions(id, moment_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX idx_moments_video_status
        ON moments(video_id, review_status, updated_at)
    """,
    """
    CREATE INDEX idx_moment_versions_moment
        ON moment_versions(moment_id, version_number)
    """,
    """
    CREATE INDEX idx_moment_evidence_version
        ON moment_evidence(moment_version_id, timestamp_seconds)
    """,
    """
    CREATE INDEX idx_moment_revision_history_moment
        ON moment_revision_history(moment_id, id)
    """,
    """
    CREATE TRIGGER moment_versions_snapshot_guard
    BEFORE INSERT ON moment_versions
    WHEN NOT EXISTS (
        SELECT 1 FROM analysis_snapshots AS snapshot
        WHERE snapshot.id = NEW.snapshot_id
          AND snapshot.video_id = NEW.video_id
          AND snapshot.status = 'completed'
          AND snapshot.validation_state = 'validated'
    )
    BEGIN
        SELECT RAISE(ABORT, 'moment version requires a completed validated snapshot for its video');
    END
    """,
    """
    CREATE TRIGGER moment_versions_immutable_update
    BEFORE UPDATE ON moment_versions
    BEGIN
        SELECT RAISE(ABORT, 'moment versions are immutable');
    END
    """,
    """
    CREATE TRIGGER moment_versions_immutable_delete
    BEFORE DELETE ON moment_versions
    BEGIN
        SELECT RAISE(ABORT, 'moment versions cannot be deleted');
    END
    """,
    """
    CREATE TRIGGER moment_evidence_immutable_update
    BEFORE UPDATE ON moment_evidence
    BEGIN
        SELECT RAISE(ABORT, 'moment evidence is immutable');
    END
    """,
    """
    CREATE TRIGGER moment_evidence_immutable_delete
    BEFORE DELETE ON moment_evidence
    BEGIN
        SELECT RAISE(ABORT, 'moment evidence cannot be deleted');
    END
    """,
    """
    CREATE TRIGGER moment_categories_immutable_update
    BEFORE UPDATE ON moment_categories
    BEGIN
        SELECT RAISE(ABORT, 'moment version categories are immutable');
    END
    """,
    """
    CREATE TRIGGER moment_categories_immutable_delete
    BEFORE DELETE ON moment_categories
    BEGIN
        SELECT RAISE(ABORT, 'moment version categories cannot be deleted');
    END
    """,
    """
    CREATE TRIGGER moment_revision_history_immutable_update
    BEFORE UPDATE ON moment_revision_history
    BEGIN
        SELECT RAISE(ABORT, 'moment revision history is immutable');
    END
    """,
    """
    CREATE TRIGGER moment_revision_history_immutable_delete
    BEFORE DELETE ON moment_revision_history
    BEGIN
        SELECT RAISE(ABORT, 'moment revision history cannot be deleted');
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
