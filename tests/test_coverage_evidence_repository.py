import pytest

from modules.media.coverage_evidence import CoverageEvidence
from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.repositories.coverage_evidence import (
    CoverageEvidenceRepository,
)


def evidence(start=0, end=5, evidence_id="chunk-1"):
    return CoverageEvidence(
        stream="audio",
        start_seconds=start,
        end_seconds=end,
        producer="transcript",
        evidence_type="completed_chunk",
        evidence_id=evidence_id,
    )


def test_repository_persists_and_restores_individual_evidence(tmp_path):
    db = connect_database(tmp_path / "library.sqlite3")
    try:
        repository = CoverageEvidenceRepository(db)
        repository.add("run-a", "/videos/ride.mp4", evidence(0, 5, "a"))
        repository.add("run-a", "/videos/ride.mp4", evidence(5, 10, "b"))

        restored = repository.list_for_run("run-a", "/videos/ride.mp4")

        assert restored == (evidence(0, 5, "a"), evidence(5, 10, "b"))
    finally:
        db.close()


def test_repository_preserves_duplicate_evidence_as_separate_events(tmp_path):
    db = connect_database(tmp_path / "library.sqlite3")
    try:
        repository = CoverageEvidenceRepository(db)
        item = evidence()
        first = repository.add("run-a", "/videos/ride.mp4", item)
        second = repository.add("run-a", "/videos/ride.mp4", item)

        assert first != second
        assert repository.list_for_run("run-a", "/videos/ride.mp4") == (item, item)
        assert repository.count("run-a") == 2
    finally:
        db.close()


def test_repository_builds_consolidated_result_without_losing_history(tmp_path):
    db = connect_database(tmp_path / "library.sqlite3")
    try:
        repository = CoverageEvidenceRepository(db)
        repository.add("run-a", "/videos/ride.mp4", evidence(0, 7, "first"))
        repository.add("run-a", "/videos/ride.mp4", evidence(5, 10, "second"))

        result = repository.build("run-a", "/videos/ride.mp4")

        key = ("audio", "transcript", "completed_chunk")
        assert len(result.evidence) == 2
        assert result.coverage_by_source[key][0].start_seconds == 0
        assert result.coverage_by_source[key][0].end_seconds == 10
    finally:
        db.close()


def test_repository_separates_runs_and_videos(tmp_path):
    db = connect_database(tmp_path / "library.sqlite3")
    try:
        repository = CoverageEvidenceRepository(db)
        repository.add("run-a", "/videos/a.mp4", evidence())
        repository.add("run-b", "/videos/a.mp4", evidence(5, 10, "b"))
        repository.add("run-a", "/videos/b.mp4", evidence(10, 15, "c"))

        assert repository.list_for_run("run-a", "/videos/a.mp4") == (evidence(),)
        assert repository.list_for_run("run-b", "/videos/a.mp4") == (
            evidence(5, 10, "b"),
        )
        assert repository.count("run-a") == 2
    finally:
        db.close()


@pytest.mark.parametrize("run_id", ["", "  ", None])
def test_repository_rejects_invalid_run_id(tmp_path, run_id):
    db = connect_database(tmp_path / "library.sqlite3")
    try:
        repository = CoverageEvidenceRepository(db)
        with pytest.raises(ValueError):
            repository.add(run_id, "/videos/ride.mp4", evidence())
    finally:
        db.close()
