"""Pipeline callback that durably records completed coverage evidence."""

from __future__ import annotations

import os
import uuid

from modules.media.coverage_evidence import CoverageResult
from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.repositories.coverage_evidence import (
    CoverageEvidenceRepository,
)
from modules.mototurismo.library.temporal_scope import TemporalInterval


class CoverageEvidenceRecorder:
    """Own a SQLite connection and evidence history for one pipeline run."""

    def __init__(self, *, database_path=None, run_id: str | None = None):
        self.run_id = uuid.uuid4().hex if run_id is None else run_id
        if not isinstance(self.run_id, str) or not self.run_id.strip():
            raise ValueError("run_id must be a non-empty string")
        self.run_id = self.run_id.strip()
        self.connection = connect_database(database_path)
        self.repository = CoverageEvidenceRepository(self.connection)
        self._closed = False

    def callback(self, video_path, evidence) -> None:
        if self._closed:
            raise RuntimeError("coverage evidence recorder is closed")
        self.repository.add(self.run_id, video_path, evidence)

    def build(
        self,
        video_path: str | os.PathLike[str],
        requested: TemporalInterval | None = None,
    ) -> CoverageResult:
        """Return immutable history and consolidated coverage for one video.

        Results are scoped to this recorder's run_id and the supplied video
        path. Evidence for other videos or other runs is never included.
        """
        if self._closed:
            raise RuntimeError("coverage evidence recorder is closed")
        return self.repository.build(self.run_id, video_path, requested)

    def close(self) -> None:
        if not self._closed:
            self.connection.close()
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False
