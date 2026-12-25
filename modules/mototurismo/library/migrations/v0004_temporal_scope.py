"""Persist verified temporal scope metadata on analysis snapshots."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 4
NAME = "temporal_scope"

_STATEMENTS = (
    """
    ALTER TABLE analysis_snapshots
    ADD COLUMN scope_kind TEXT NOT NULL DEFAULT 'unknown'
    CHECK (scope_kind IN ('full', 'partial', 'unknown'))
    """,
    """
    ALTER TABLE analysis_snapshots
    ADD COLUMN temporal_scope_json TEXT
    CHECK (
        temporal_scope_json IS NULL
        OR json_valid(temporal_scope_json)
    )
    """,
    """
    CREATE TRIGGER analysis_snapshots_temporal_scope_insert_guard
    BEFORE INSERT ON analysis_snapshots
    WHEN
        (NEW.scope_kind = 'unknown' AND NEW.temporal_scope_json IS NOT NULL)
        OR
        (NEW.scope_kind IN ('full', 'partial')
         AND (
             NEW.temporal_scope_json IS NULL
             OR json_type(NEW.temporal_scope_json) IS NOT 'object'
             OR json_type(
                 NEW.temporal_scope_json, '$.schema_version'
             ) IS NOT 'integer'
             OR json_extract(
                 NEW.temporal_scope_json, '$.schema_version'
             ) IS NOT 1
             OR json_type(
                 NEW.temporal_scope_json, '$.scope_kind'
             ) IS NOT 'text'
             OR json_extract(
                 NEW.temporal_scope_json, '$.scope_kind'
             ) IS NOT NEW.scope_kind
         ))
    BEGIN
        SELECT RAISE(ABORT, 'invalid temporal scope metadata');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_temporal_scope_update_guard
    BEFORE UPDATE OF scope_kind, temporal_scope_json ON analysis_snapshots
    WHEN
        (NEW.scope_kind = 'unknown' AND NEW.temporal_scope_json IS NOT NULL)
        OR
        (NEW.scope_kind IN ('full', 'partial')
         AND (
             NEW.temporal_scope_json IS NULL
             OR json_type(NEW.temporal_scope_json) IS NOT 'object'
             OR json_type(
                 NEW.temporal_scope_json, '$.schema_version'
             ) IS NOT 'integer'
             OR json_extract(
                 NEW.temporal_scope_json, '$.schema_version'
             ) IS NOT 1
             OR json_type(
                 NEW.temporal_scope_json, '$.scope_kind'
             ) IS NOT 'text'
             OR json_extract(
                 NEW.temporal_scope_json, '$.scope_kind'
             ) IS NOT NEW.scope_kind
         ))
    BEGIN
        SELECT RAISE(ABORT, 'invalid temporal scope metadata');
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
