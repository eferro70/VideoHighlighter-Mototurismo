"""Durable append-only repository for temporal coverage evidence."""

from __future__ import annotations

import os
import sqlite3
from typing import Iterable

from modules.media.coverage_evidence import (
    CoverageEvidence,
    CoverageEvidenceCollector,
    CoverageResult,
)
from modules.mototurismo.library.database import transaction, utc_now


class CoverageEvidenceRepository:
    """Persist each proof independently; never deduplicate the audit history."""

    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def add(
        self,
        run_id: str,
        video_path: str | os.PathLike[str],
        evidence: CoverageEvidence,
    ) -> int:
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("run_id must be a non-empty string")
        path = os.fsdecode(os.fspath(video_path)).strip()
        if not path:
            raise ValueError("video_path must be a non-empty path")
        if not isinstance(evidence, CoverageEvidence):
            raise TypeError("evidence must be a CoverageEvidence")

        with transaction(self.connection):
            cursor = self.connection.execute(
                """
                INSERT INTO coverage_evidence(
                    run_id, video_path, stream, start_seconds, end_seconds,
                    producer, evidence_type, evidence_id, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id.strip(),
                    os.path.abspath(os.path.expanduser(path)),
                    evidence.stream,
                    evidence.start_seconds,
                    evidence.end_seconds,
                    evidence.producer,
                    evidence.evidence_type,
                    evidence.evidence_id,
                    utc_now(),
                ),
            )
            return int(cursor.lastrowid)

    def list_for_run(
        self, run_id: str, video_path: str | os.PathLike[str] | None = None
    ) -> tuple[CoverageEvidence, ...]:
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("run_id must be a non-empty string")
        if video_path is None:
            rows = self.connection.execute(
                """
                SELECT stream, start_seconds, end_seconds, producer,
                       evidence_type, evidence_id
                FROM coverage_evidence
                WHERE run_id = ?
                ORDER BY id
                """,
                (run_id.strip(),),
            ).fetchall()
        else:
            path = os.path.abspath(os.path.expanduser(os.fsdecode(os.fspath(video_path))))
            rows = self.connection.execute(
                """
                SELECT stream, start_seconds, end_seconds, producer,
                       evidence_type, evidence_id
                FROM coverage_evidence
                WHERE run_id = ? AND video_path = ?
                ORDER BY id
                """,
                (run_id.strip(), path),
            ).fetchall()
        return tuple(CoverageEvidence(**dict(row)) for row in rows)

    def build(
        self,
        run_id: str,
        video_path: str | os.PathLike[str],
        requested=None,
    ) -> CoverageResult:
        collector = CoverageEvidenceCollector()
        for evidence in self.list_for_run(run_id, video_path):
            collector.add(evidence)
        return collector.build(requested)

    def count(self, run_id: str) -> int:
        row = self.connection.execute(
            "SELECT count(*) AS total FROM coverage_evidence WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        return int(row["total"])
