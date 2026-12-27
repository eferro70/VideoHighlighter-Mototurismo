import pytest

from modules.media.coverage_evidence import CoverageEvidence
from modules.mototurismo.analysis.coverage_recorder import CoverageEvidenceRecorder
from modules.mototurismo.library.temporal_scope import TemporalInterval


def evidence(start, end, *, producer="motion", evidence_id=None):
    return CoverageEvidence(
        stream="video",
        start_seconds=start,
        end_seconds=end,
        producer=producer,
        evidence_type="completed_frame_pair",
        evidence_id=evidence_id,
    )


def test_recorder_build_preserves_history_and_calculates_gaps(tmp_path):
    recorder = CoverageEvidenceRecorder(
        database_path=tmp_path / "coverage.sqlite3",
        run_id="run-a",
    )
    try:
        recorder.callback("/videos/ride.mp4", evidence(0, 5, evidence_id="first"))
        recorder.callback("/videos/ride.mp4", evidence(4, 8, evidence_id="second"))
        recorder.callback("/videos/ride.mp4", evidence(0, 5, evidence_id="duplicate"))

        result = recorder.build(
            "/videos/ride.mp4",
            requested=TemporalInterval(0, 10),
        )

        source = ("video", "motion", "completed_frame_pair")
        assert [item.evidence_id for item in result.evidence] == [
            "first",
            "second",
            "duplicate",
        ]
        assert result.coverage_by_source[source] == (TemporalInterval(0, 8),)
        assert result.gaps_by_source[source] == (TemporalInterval(8, 10),)
    finally:
        recorder.close()


def test_recorder_build_is_scoped_to_one_video(tmp_path):
    recorder = CoverageEvidenceRecorder(
        database_path=tmp_path / "coverage.sqlite3",
        run_id="run-a",
    )
    try:
        recorder.callback("/videos/a.mp4", evidence(0, 5, evidence_id="a"))
        recorder.callback("/videos/b.mp4", evidence(5, 10, evidence_id="b"))

        result = recorder.build("/videos/a.mp4")

        assert [item.evidence_id for item in result.evidence] == ["a"]
    finally:
        recorder.close()


def test_recorder_build_is_scoped_to_its_run(tmp_path):
    database_path = tmp_path / "coverage.sqlite3"
    first = CoverageEvidenceRecorder(database_path=database_path, run_id="run-a")
    second = CoverageEvidenceRecorder(database_path=database_path, run_id="run-b")
    try:
        first.callback("/videos/ride.mp4", evidence(0, 5, evidence_id="a"))
        second.callback("/videos/ride.mp4", evidence(5, 10, evidence_id="b"))

        result = first.build("/videos/ride.mp4")

        assert [item.evidence_id for item in result.evidence] == ["a"]
    finally:
        first.close()
        second.close()


def test_recorder_build_with_no_evidence_is_empty_and_does_not_invent_coverage(
    tmp_path,
):
    recorder = CoverageEvidenceRecorder(
        database_path=tmp_path / "coverage.sqlite3",
        run_id="run-empty",
    )
    try:
        result = recorder.build(
            "/videos/ride.mp4",
            requested=TemporalInterval(0, 10),
        )

        assert result.evidence == ()
        assert result.coverage_by_source == {}
        assert result.gaps_by_source == {}
    finally:
        recorder.close()


@pytest.mark.parametrize("run_id", ["", "  "])
def test_recorder_rejects_empty_run_id(tmp_path, run_id):
    with pytest.raises(ValueError, match="run_id"):
        CoverageEvidenceRecorder(
            database_path=tmp_path / "coverage.sqlite3",
            run_id=run_id,
        )


def test_recorder_rejects_build_after_close(tmp_path):
    recorder = CoverageEvidenceRecorder(
        database_path=tmp_path / "coverage.sqlite3",
        run_id="run-a",
    )
    recorder.close()

    with pytest.raises(RuntimeError, match="closed"):
        recorder.build("/videos/ride.mp4")


def test_recorder_rejects_callback_after_close(tmp_path):
    recorder = CoverageEvidenceRecorder(
        database_path=tmp_path / "coverage.sqlite3",
        run_id="run-a",
    )
    recorder.close()

    with pytest.raises(RuntimeError, match="closed"):
        recorder.callback("/videos/ride.mp4", evidence(0, 5))
