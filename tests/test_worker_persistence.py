from modules.media.coverage_evidence import CoverageEvidence
from modules.mototurismo.analysis.coverage_recorder import CoverageEvidenceRecorder
from modules.mototurismo.analysis.worker_persistence import persist_worker_analysis
from modules.mototurismo.library.repositories.analysis_snapshots import AnalysisSnapshotRepository


def _analysis_data():
    return {
        "cache_complete": True,
        "pipeline_version": "worker-persistence-test-1",
        "analysis_signature": "worker-persistence-test",
        "analysis_parameters": {"sample_rate": 5},
        "video_metadata": {"duration": 10.0, "fps": 30.0},
        "transcript": {"segments": [], "cached_full_transcript": True},
        "objects": [],
        "actions": [],
        "actions_all": [],
        "scenes": [],
        "motion_events": [],
        "audio": {},
    }


def test_worker_persists_in_memory_analysis_and_decoder_scope(tmp_path):
    database_path = tmp_path / "library.sqlite3"
    video_path = tmp_path / "ride.mp4"
    video_path.write_bytes(b"synthetic-video")
    recorder = CoverageEvidenceRecorder(
        database_path=database_path,
        run_id="worker-run",
    )
    try:
        recorder.callback(
            video_path,
            CoverageEvidence(
                stream="video",
                start_seconds=0.0,
                end_seconds=10.0,
                producer="video_decoder",
                evidence_type="decoded_chunk",
                evidence_id="chunk-000000-part-000",
            ),
        )
        recorder.callback(
            video_path,
            CoverageEvidence(
                stream="video",
                start_seconds=0.0,
                end_seconds=5.0,
                producer="motion",
                evidence_type="completed_window",
                evidence_id="motion-1",
            ),
        )

        analysis = _analysis_data()
        analysis["_coverage_stream_metadata"] = {
            "video": {
                "method": "sequential_pyav_pts_decode",
                "measured": True,
                "frame_rate_mode": "unknown",
                "boundary_resolution_seconds": 1 / 30,
                "first_pts_seconds": 100.0,
                "last_pts_seconds": 109.9666666667,
            }
        }

        result = persist_worker_analysis(
            recorder,
            video_path,
            analysis,
            analysis["analysis_parameters"],
            False,
        )
        snapshot = AnalysisSnapshotRepository(recorder.connection).get(
            result.snapshot_id
        )

        assert snapshot.coverage_run_id == "worker-run"
        assert snapshot.coverage_result is not None
        assert len(snapshot.coverage_result.evidence) == 2
        assert snapshot.scope_kind == "full"
        assert snapshot.temporal_scope.streams["video"].coverage_intervals
        assert snapshot.temporal_scope.streams["video"].method == (
            "sequential_pyav_pts_decode"
        )
    finally:
        recorder.close()


def test_worker_keeps_scope_unknown_without_decoder_evidence(tmp_path):
    database_path = tmp_path / "library.sqlite3"
    video_path = tmp_path / "ride.mp4"
    video_path.write_bytes(b"synthetic-video")
    recorder = CoverageEvidenceRecorder(
        database_path=database_path,
        run_id="worker-run-no-decoder",
    )
    try:
        recorder.callback(
            video_path,
            CoverageEvidence(
                stream="video",
                start_seconds=0.0,
                end_seconds=4.0,
                producer="motion",
                evidence_type="completed_window",
                evidence_id="motion-1",
            ),
        )
        result = persist_worker_analysis(
            recorder,
            video_path,
            _analysis_data(),
            {"sample_rate": 5},
            False,
        )
        snapshot = AnalysisSnapshotRepository(recorder.connection).get(
            result.snapshot_id
        )
        assert snapshot.coverage_run_id == "worker-run-no-decoder"
        assert snapshot.coverage_result is not None
        assert snapshot.temporal_scope is None
        assert snapshot.scope_kind == "unknown"
    finally:
        recorder.close()


def test_worker_keeps_coverage_unknown_when_no_evidence_exists(tmp_path):
    database_path = tmp_path / "library.sqlite3"
    video_path = tmp_path / "ride.mp4"
    video_path.write_bytes(b"synthetic-video")
    recorder = CoverageEvidenceRecorder(
        database_path=database_path,
        run_id="worker-run-empty",
    )
    try:
        result = persist_worker_analysis(
            recorder,
            video_path,
            _analysis_data(),
            {"sample_rate": 5},
            False,
        )
        snapshot = AnalysisSnapshotRepository(recorder.connection).get(
            result.snapshot_id
        )
        assert snapshot.coverage_run_id is None
        assert snapshot.coverage_result is None
        assert snapshot.temporal_scope is None
        assert snapshot.scope_kind == "unknown"
    finally:
        recorder.close()



def test_worker_batch_snapshots_keep_video_evidence_isolated(tmp_path):
    from pathlib import Path

    database_path = tmp_path / "library.sqlite3"
    first_video = tmp_path / "first.mp4"
    second_video = tmp_path / "second.mp4"
    first_video.write_bytes(b"first-video")
    second_video.write_bytes(b"second-video")
    recorder = CoverageEvidenceRecorder(
        database_path=database_path,
        run_id="worker-batch-run",
    )
    try:
        for video_path, evidence_id in (
            (first_video, "first-chunk"),
            (second_video, "second-chunk"),
        ):
            recorder.callback(
                video_path,
                CoverageEvidence(
                    stream="video",
                    start_seconds=0.0,
                    end_seconds=10.0,
                    producer="video_decoder",
                    evidence_type="decoded_chunk",
                    evidence_id=evidence_id,
                ),
            )

        results = []
        for video_path in (first_video, second_video):
            results.append(
                persist_worker_analysis(
                    recorder,
                    video_path,
                    _analysis_data(),
                    {"sample_rate": 5},
                    False,
                )
            )

        repository = AnalysisSnapshotRepository(recorder.connection)
        first_snapshot = repository.get(results[0].snapshot_id)
        second_snapshot = repository.get(results[1].snapshot_id)
        assert [
            item.evidence_id for item in first_snapshot.coverage_result.evidence
        ] == ["first-chunk"]
        assert [
            item.evidence_id for item in second_snapshot.coverage_result.evidence
        ] == ["second-chunk"]
        assert Path(results[0].payload_path).parent.parent == tmp_path / "snapshots"
        assert Path(results[1].payload_path).parent.parent == tmp_path / "snapshots"
    finally:
        recorder.close()
