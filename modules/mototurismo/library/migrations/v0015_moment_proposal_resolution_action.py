"""Record requested resolution action without rewriting historical rows."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 15
NAME = "moment_proposal_resolution_action"

_STATEMENTS = (
    """
    ALTER TABLE moment_proposal_resolutions
    ADD COLUMN resolution_action TEXT
        CHECK (
            resolution_action IS NULL
            OR resolution_action IN ('approve', 'associate', 'reject')
        )
    """,
    """
    CREATE TRIGGER moment_proposal_resolutions_action_guard
    BEFORE INSERT ON moment_proposal_resolutions
    WHEN NEW.resolution_action IS NOT NULL
     AND (
         (NEW.resolution_action IN ('approve', 'associate')
             AND NEW.decision != 'associated')
         OR (NEW.resolution_action = 'reject'
             AND NEW.decision != 'discarded')
     )
    BEGIN
        SELECT RAISE(ABORT, 'resolution_action must match decision');
    END
    """,
)


def checksum() -> str:
    payload = "\n".join(statement.strip() for statement in _STATEMENTS).encode()
    return hashlib.sha256(payload).hexdigest()


def upgrade(connection: sqlite3.Connection) -> None:
    for statement in _STATEMENTS:
        connection.execute(statement)
