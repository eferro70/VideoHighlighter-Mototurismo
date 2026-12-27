"""Persist every completed temporal coverage evidence item."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 6
NAME = "coverage_evidence_history"

_STATEMENTS = (
    """
    CREATE TABLE coverage_evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL CHECK (length(trim(run_id)) > 0),
        video_path TEXT NOT NULL CHECK (length(trim(video_path)) > 0),
        stream TEXT NOT NULL CHECK (stream IN ('audio', 'video')),
        start_seconds REAL NOT NULL,
        end_seconds REAL NOT NULL,
        producer TEXT NOT NULL CHECK (length(trim(producer)) > 0),
        evidence_type TEXT NOT NULL CHECK (length(trim(evidence_type)) > 0),
        evidence_id TEXT,
        recorded_at TEXT NOT NULL,
        CHECK (end_seconds > start_seconds)
    )
    """,
    """
    CREATE INDEX idx_coverage_evidence_run_video
        ON coverage_evidence(run_id, video_path, id)
    """,
    """
    CREATE INDEX idx_coverage_evidence_video
        ON coverage_evidence(video_path, id)
    """,
)


def checksum() -> str:
    payload = "\n".join(statement.strip() for statement in _STATEMENTS).encode()
    return hashlib.sha256(payload).hexdigest()


def upgrade(connection: sqlite3.Connection) -> None:
    for statement in _STATEMENTS:
        connection.execute(statement)
