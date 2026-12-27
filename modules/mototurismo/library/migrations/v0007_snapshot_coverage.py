"""Persist immutable coverage evidence results on analysis snapshots."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 7
NAME = "snapshot_coverage_results"

_STATEMENTS = (
    """
    ALTER TABLE analysis_snapshots
    ADD COLUMN coverage_run_id TEXT
    CHECK (
        coverage_run_id IS NULL
        OR length(trim(coverage_run_id)) > 0
    )
    """,
    """
    ALTER TABLE analysis_snapshots
    ADD COLUMN coverage_result_json TEXT
    CHECK (
        coverage_result_json IS NULL
        OR (
            json_valid(coverage_result_json)
            AND json_type(coverage_result_json) = 'object'
        )
    )
    """,
    """
    CREATE TRIGGER analysis_snapshots_coverage_insert_guard
    BEFORE INSERT ON analysis_snapshots
    WHEN
        (NEW.coverage_run_id IS NULL) <> (NEW.coverage_result_json IS NULL)
    BEGIN
        SELECT RAISE(ABORT, 'coverage run and result must be stored together');
    END
    """,
    """
    CREATE TRIGGER analysis_snapshots_coverage_update_guard
    BEFORE UPDATE OF coverage_run_id, coverage_result_json
    ON analysis_snapshots
    WHEN
        (NEW.coverage_run_id IS NULL) <> (NEW.coverage_result_json IS NULL)
    BEGIN
        SELECT RAISE(ABORT, 'coverage run and result must be stored together');
    END
    """,
)


def checksum() -> str:
    payload = "\n".join(statement.strip() for statement in _STATEMENTS).encode()
    return hashlib.sha256(payload).hexdigest()


def upgrade(connection: sqlite3.Connection) -> None:
    for statement in _STATEMENTS:
        connection.execute(statement)
