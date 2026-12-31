"""Append-only decisions resolving retained ambiguous moment proposals."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 13
NAME = "moment_proposal_resolution"

_STATEMENTS = (
    """
    CREATE UNIQUE INDEX idx_pending_moment_proposals_identity
        ON pending_moment_proposals(snapshot_id, video_id, proposal_key)
    """,
    """
    CREATE TABLE moment_proposal_resolutions (
        snapshot_id TEXT NOT NULL,
        video_id TEXT NOT NULL,
        proposal_key TEXT NOT NULL,
        decision TEXT NOT NULL CHECK (decision IN ('associated', 'discarded')),
        moment_id TEXT,
        actor TEXT NOT NULL CHECK (length(trim(actor)) > 0),
        resolved_at TEXT NOT NULL,
        PRIMARY KEY (snapshot_id, proposal_key),
        CHECK (
            (decision = 'associated' AND moment_id IS NOT NULL)
            OR (decision = 'discarded' AND moment_id IS NULL)
        ),
        FOREIGN KEY (snapshot_id, video_id, proposal_key)
            REFERENCES pending_moment_proposals(snapshot_id, video_id, proposal_key)
            ON DELETE RESTRICT,
        FOREIGN KEY (moment_id, video_id)
            REFERENCES moments(id, video_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE TRIGGER moment_proposal_resolutions_candidate_guard
    BEFORE INSERT ON moment_proposal_resolutions
    WHEN NEW.decision = 'associated'
     AND NOT EXISTS (
        SELECT 1
        FROM pending_moment_proposals AS proposal
        JOIN json_each(proposal.compatible_moment_ids_json) AS candidate
          ON candidate.value = NEW.moment_id
        WHERE proposal.snapshot_id = NEW.snapshot_id
          AND proposal.video_id = NEW.video_id
          AND proposal.proposal_key = NEW.proposal_key
    )
    BEGIN
        SELECT RAISE(
            ABORT,
            'resolved moment must be one of the recorded candidates'
        );
    END
    """,
    """
    CREATE TRIGGER moment_proposal_resolutions_version_guard
    BEFORE INSERT ON moment_proposal_resolutions
    WHEN NEW.decision = 'associated'
     AND NOT EXISTS (
        SELECT 1 FROM moment_versions AS version
        WHERE version.moment_id = NEW.moment_id
          AND version.video_id = NEW.video_id
          AND version.snapshot_id = NEW.snapshot_id
    )
    BEGIN
        SELECT RAISE(
            ABORT,
            'resolved moment requires a version from its source snapshot'
        );
    END
    """,
    """
    CREATE TRIGGER moment_proposal_resolutions_immutable_update
    BEFORE UPDATE ON moment_proposal_resolutions
    BEGIN
        SELECT RAISE(ABORT, 'moment proposal resolutions are immutable');
    END
    """,
    """
    CREATE TRIGGER moment_proposal_resolutions_immutable_delete
    BEFORE DELETE ON moment_proposal_resolutions
    BEGIN
        SELECT RAISE(ABORT, 'moment proposal resolutions are immutable');
    END
    """,
)


def checksum() -> str:
    payload = "\n".join(statement.strip() for statement in _STATEMENTS).encode()
    return hashlib.sha256(payload).hexdigest()


def upgrade(connection: sqlite3.Connection) -> None:
    for statement in _STATEMENTS:
        connection.execute(statement)
