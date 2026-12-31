"""Persist proposal-to-moment identity across analysis snapshots."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 11
NAME = "moment_proposal_matches"

_STATEMENTS = (
    """
    CREATE TABLE moment_proposal_matches (
        snapshot_id TEXT NOT NULL,
        video_id TEXT NOT NULL,
        proposal_key TEXT NOT NULL CHECK (length(trim(proposal_key)) > 0),
        moment_id TEXT NOT NULL,
        matched_at TEXT NOT NULL,
        PRIMARY KEY (snapshot_id, proposal_key),
        UNIQUE (snapshot_id, moment_id),
        FOREIGN KEY (snapshot_id, video_id)
            REFERENCES analysis_snapshots(id, video_id) ON DELETE RESTRICT,
        FOREIGN KEY (moment_id, video_id)
            REFERENCES moments(id, video_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE INDEX idx_moment_proposal_matches_moment
        ON moment_proposal_matches(moment_id, matched_at)
    """,
    """
    CREATE TRIGGER moment_proposal_matches_immutable_update
    BEFORE UPDATE ON moment_proposal_matches
    BEGIN
        SELECT RAISE(ABORT, 'moment proposal matches are immutable');
    END
    """,
    """
    CREATE TRIGGER moment_proposal_matches_immutable_delete
    BEFORE DELETE ON moment_proposal_matches
    BEGIN
        SELECT RAISE(ABORT, 'moment proposal matches are immutable');
    END
    """,
)


def checksum() -> str:
    payload = "\n".join(statement.strip() for statement in _STATEMENTS).encode()
    return hashlib.sha256(payload).hexdigest()


def upgrade(connection: sqlite3.Connection) -> None:
    for statement in _STATEMENTS:
        connection.execute(statement)
