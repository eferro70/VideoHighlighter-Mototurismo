"""Store supplemental, auditable fields for each moment evidence observation."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 9
NAME = "moment_evidence_details"

_STATEMENTS = (
    """
    ALTER TABLE moment_evidence
    ADD COLUMN details_json TEXT CHECK (
        details_json IS NULL OR
        (json_valid(details_json) AND json_type(details_json) = 'object')
    )
    """,
)


def checksum() -> str:
    payload = "\n".join(statement.strip() for statement in _STATEMENTS).encode()
    return hashlib.sha256(payload).hexdigest()


def upgrade(connection: sqlite3.Connection) -> None:
    for statement in _STATEMENTS:
        connection.execute(statement)
