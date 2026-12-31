"""Allow manual review when legacy timelines lack matching tolerance."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 14
NAME = "legacy_pending_proposals"

_STATEMENTS = (
    """
    CREATE TABLE pending_moment_proposals_v14 (
        snapshot_id TEXT NOT NULL,
        video_id TEXT NOT NULL,
        proposal_key TEXT NOT NULL CHECK (length(trim(proposal_key)) > 0),
        proposal_json TEXT NOT NULL CHECK (
            json_valid(proposal_json) AND json_type(proposal_json) = 'object'
        ),
        compatible_moment_ids_json TEXT NOT NULL CHECK (
            json_valid(compatible_moment_ids_json)
            AND json_type(compatible_moment_ids_json) = 'array'
        ),
        matching_status TEXT NOT NULL DEFAULT 'candidates_known' CHECK (
            matching_status IN ('candidates_known', 'historical_tolerance_missing')
        ),
        created_at TEXT NOT NULL,
        CHECK (
            (matching_status = 'historical_tolerance_missing'
                AND json_array_length(compatible_moment_ids_json) = 0)
            OR (matching_status = 'candidates_known'
                AND json_array_length(compatible_moment_ids_json) > 0)
        ),
        PRIMARY KEY (snapshot_id, proposal_key),
        UNIQUE (snapshot_id, video_id, proposal_key),
        FOREIGN KEY (snapshot_id, video_id)
            REFERENCES analysis_snapshots(id, video_id) ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE moment_proposal_resolutions_v14 (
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
            REFERENCES pending_moment_proposals_v14(snapshot_id, video_id, proposal_key)
            ON DELETE RESTRICT,
        FOREIGN KEY (moment_id, video_id)
            REFERENCES moments(id, video_id) ON DELETE RESTRICT
    )
    """,
    """
    INSERT INTO pending_moment_proposals_v14(
        snapshot_id, video_id, proposal_key, proposal_json,
        compatible_moment_ids_json, matching_status, created_at
    )
    SELECT snapshot_id, video_id, proposal_key, proposal_json,
           compatible_moment_ids_json, 'candidates_known', created_at
    FROM pending_moment_proposals
    """,
    """
    INSERT INTO moment_proposal_resolutions_v14(
        snapshot_id, video_id, proposal_key, decision, moment_id, actor, resolved_at
    )
    SELECT snapshot_id, video_id, proposal_key, decision, moment_id, actor, resolved_at
    FROM moment_proposal_resolutions
    """,
    "DROP TABLE moment_proposal_resolutions",
    "DROP TABLE pending_moment_proposals",
    "ALTER TABLE pending_moment_proposals_v14 RENAME TO pending_moment_proposals",
    "ALTER TABLE moment_proposal_resolutions_v14 RENAME TO moment_proposal_resolutions",
    """
    CREATE UNIQUE INDEX idx_pending_moment_proposals_identity
        ON pending_moment_proposals(snapshot_id, video_id, proposal_key)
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
        SELECT RAISE(ABORT, 'pending proposal candidates must belong to its video');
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
    CREATE TRIGGER moment_proposal_resolutions_candidate_guard
    BEFORE INSERT ON moment_proposal_resolutions
    WHEN NEW.decision = 'associated'
     AND EXISTS (
        SELECT 1
        FROM pending_moment_proposals AS proposal
        WHERE proposal.snapshot_id = NEW.snapshot_id
          AND proposal.video_id = NEW.video_id
          AND proposal.proposal_key = NEW.proposal_key
          AND json_array_length(proposal.compatible_moment_ids_json) > 0
          AND NOT EXISTS (
              SELECT 1
              FROM json_each(proposal.compatible_moment_ids_json) AS candidate
              WHERE candidate.value = NEW.moment_id
          )
     )
    BEGIN
        SELECT RAISE(ABORT, 'resolved moment must be one of the recorded candidates');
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
        SELECT RAISE(ABORT, 'resolved moment requires a version from its source snapshot');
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
