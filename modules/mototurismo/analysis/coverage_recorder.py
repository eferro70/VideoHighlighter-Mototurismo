"""Pipeline callback that durably records completed coverage evidence."""

from __future__ import annotations

import os
import uuid

from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.repositories.coverage_evidence import (
    CoverageEvidenceRepository,
)


class CoverageEvidenceRecorder:
    """Own a SQLite connection for one pipeline invocation."""

    def __init__(self, *, database_path=None, run_id: str | None = None):
        self.run_id = run_id or uuid.uuid4().hex
        if not isinstance(self.run_id, str) or not self.run_id.strip():
            raise ValueError("run_id must be a non-empty string")
        self.connection = connect_database(database_path)
        self.repository = CoverageEvidenceRepository(self.connection)
        self._closed = False

    def callback(self, video_path, evidence) -> None:
        if self._closed:
            raise RuntimeError("coverage evidence recorder is closed")
        self.repository.add(self.run_id, video_path, evidence)

    def close(self) -> None:
        if not self._closed:
            self.connection.close()
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False
