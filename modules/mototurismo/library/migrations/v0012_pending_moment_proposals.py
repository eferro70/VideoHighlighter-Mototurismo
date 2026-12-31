"""Retain ambiguous generated proposals and tighten proposal source integrity."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 12
NAME = "pending_moment_proposals"

_STATEMENTS = (
    """
    CREATE TABLE pending_moment_proposals (
        snapshot_id TEXT NOT NULL,
        video_id TEXT NOT NULL,
        proposal_key TEXT NOT NULL CHECK (length(trim(proposal_key)) > 0),
        proposal_json TEXT NOT NULL CHECK (
            json_valid(proposal_json) AND json_type(proposal_json) = 'object'
        ),
        compatible_moment_ids_json TEXT NOT NULL CHECK (
            json_valid(compatible_moment_ids_json)
            AND json_type(compatible_moment_ids_json) = 'array'
            AND json_array_length(compatible_moment_ids_json) > 0
        ),
        created_at TEXT NOT NULL,
        PRIMARY KEY (snapshot_id, proposal_key),
        FOREIGN KEY (snapshot_id, video_id)
            REFERENCES analysis_snapshots(id, video_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE TRIGGER pending_moment_proposals_video_guard
    BEFORE INSERT ON pending_moment_proposals
    WHEN EXISTS (
        SELECT 1
        FROM json_each(NEW.compatible_moment_ids_json) AS candidate
        LEFT JOIN moments AS moment
          ON moment.id = candidate.value
         AND moment.video_id = NEW.video_id
        WHERE moment.id IS NULL
    )
    BEGIN
        SELECT RAISE(
            ABORT,
            'pending proposal candidates must belong to its video'
        );
    END
    """,
    """
    CREATE TRIGGER pending_moment_proposals_immutable_update
    BEFORE UPDATE ON pending_moment_proposals
    BEGIN
        SELECT RAISE(ABORT, 'pending moment proposals are immutable');
    END
    """,
    """
    CREATE TRIGGER pending_moment_proposals_immutable_delete
    BEFORE DELETE ON pending_moment_proposals
    BEGIN
        SELECT RAISE(ABORT, 'pending moment proposals are immutable');
    END
    """,
    """
    CREATE TRIGGER moment_proposal_matches_version_guard
    BEFORE INSERT ON moment_proposal_matches
    WHEN NOT EXISTS (
        SELECT 1 FROM moment_versions AS version
        WHERE version.moment_id = NEW.moment_id
          AND version.video_id = NEW.video_id
          AND version.snapshot_id = NEW.snapshot_id
    )
    BEGIN
        SELECT RAISE(
            ABORT,
            'moment proposal match requires a version from its snapshot'
        );
    END
    """,
)


def checksum() -> str:
    payload = "\n".join(statement.strip() for statement in _STATEMENTS).encode()
    return hashlib.sha256(payload).hexdigest()


def upgrade(connection: sqlite3.Connection) -> None:
    for statement in _STATEMENTS:
        connection.execute(statement)
