import pytest
from modules.media.coverage_evidence import CoverageEvidence, CoverageEvidenceCollector
from modules.mototurismo.analysis.coverage_scope import build_temporal_scope
from modules.mototurismo.analysis.snapshot_service import persist_cached_analysis
from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.repositories.analysis_snapshots import (
    AnalysisSnapshotRepository,
)
from modules.mototurismo.library.repositories.coverage_evidence import (
    CoverageEvidenceRepository,
)
from modules.mototurismo.library.temporal_scope import TemporalInterval


def _evidence(stream, start, end, producer):
    return CoverageEvidence(
        stream=stream,
        start_seconds=start,
        end_seconds=end,
        producer=producer,
        evidence_type=(
            "decoded_chunk"
            if producer in {"video_decoder", "audio_decoder"}
            else "completed_chunk"
        ),
        evidence_id=f"{producer}-{start}",
    )


def _cache_data():
    return {
        "cache_complete": True,
        "pipeline_version": "coverage-test-1",
        "analysis_signature": "coverage-test",
        "analysis_parameters": {},
        "video_metadata": {"duration": 20.0, "fps": 30.0},
        "transcript": {"segments": [], "cached_full_transcript": True},
        "objects": [],
        "actions": [],
        "actions_all": [],
        "scenes": [],
        "motion_events": [],
        "audio": {},
    }


class _Cache:
    def load(self, _path, params=None):
        return _cache_data()


def test_snapshot_persists_consolidated_result_and_run_reference(tmp_path):
    database_path = tmp_path / "library.sqlite3"
    video_path = tmp_path / "ride.mp4"
    video_path.write_bytes(b"video")
    connection = connect_database(database_path)
    try:
        evidence = CoverageEvidenceRepository(connection)
        evidence.add("run-a", video_path, _evidence("audio", 0, 5, "transcript"))
        evidence.add("run-a", video_path, _evidence("audio", 5, 10, "transcript"))

        result = persist_cached_analysis(
            connection,
            _Cache(),
            video_path,
            payload_dir=tmp_path / "snapshots",
            coverage_run_id="run-a",
        )
        snapshot = AnalysisSnapshotRepository(connection).get(result.snapshot_id)

        assert snapshot.coverage_run_id == "run-a"
        assert snapshot.coverage_result is not None
        assert len(snapshot.coverage_result.evidence) == 2
        source = ("audio", "transcript", "completed_chunk")
        assert snapshot.coverage_result.coverage_by_source[source] == (
            TemporalInterval(0, 5),
            TemporalInterval(5, 10),
        )
        assert snapshot.coverage_result.gaps_by_source[source] == (
            TemporalInterval(10, 20),
        )
        assert snapshot.scope_kind == "unknown"
        assert snapshot.temporal_scope is None
    finally:
        connection.close()

    reopened = connect_database(database_path)
    try:
        restored = AnalysisSnapshotRepository(reopened).get(result.snapshot_id)
        assert restored.coverage_run_id == "run-a"
        assert restored.coverage_result.to_dict() == snapshot.coverage_result.to_dict()
    finally:
        reopened.close()


def test_temporal_scope_v2_requires_video_evidence():
    collector = CoverageEvidenceCollector()
    collector.add(_evidence("audio", 0, 10, "transcript"))
    result = collector.build(TemporalInterval(0, 10))

    assert build_temporal_scope(
        result,
        source_duration_seconds=10,
        requested=TemporalInterval(0, 10),
        stream_metadata={
            "audio": {
                "method": "completed_audio_chunks",
                "measured": True,
                "sample_rate_hz": 48000,
            }
        },
    ) is None


def test_temporal_scope_v2_does_not_treat_transcript_as_audio_decode():
    collector = CoverageEvidenceCollector()
    collector.add(_evidence("video", 0, 10, "video_decoder"))
    collector.add(_evidence("audio", 2, 10, "transcript"))
    result = collector.build(TemporalInterval(0, 10))

    scope = build_temporal_scope(
        result,
        source_duration_seconds=10,
        requested=TemporalInterval(0, 10),
        stream_metadata=_video_metadata(),
    )

    assert scope is not None
    assert scope.schema_version == 2
    assert scope.scope_kind == "full"
    assert scope.processed_duration_seconds == 10
    assert set(scope.streams) == {"video"}
    assert scope.streams["video"].coverage_intervals == (
        TemporalInterval(0, 10),
    )


def _video_metadata():
    return {
        "video": {
            "method": "measured_video_frames",
            "measured": True,
            "frame_rate_mode": "cfr",
            "boundary_resolution_seconds": 1 / 30,
            "first_pts_seconds": 0,
            "last_pts_seconds": 10 - 1 / 30,
        }
    }


def test_temporal_scope_does_not_union_different_video_producers():
    collector = CoverageEvidenceCollector()
    collector.add(_evidence("video", 0, 5, "motion"))
    collector.add(_evidence("video", 5, 10, "objects"))
    result = collector.build(TemporalInterval(0, 10))

    # The union would look like full coverage, but neither producer did it.
    assert build_temporal_scope(
        result,
        source_duration_seconds=10,
        requested=TemporalInterval(0, 10),
        stream_metadata=_video_metadata(),
    ) is None


def test_temporal_scope_explicitly_selects_only_video_decoder():
    collector = CoverageEvidenceCollector()
    collector.add(_evidence("video", 0, 10, "video_decoder"))
    collector.add(_evidence("video", 0, 5, "motion"))
    collector.add(_evidence("video", 5, 10, "objects"))
    result = collector.build(TemporalInterval(0, 10))

    scope = build_temporal_scope(
        result,
        source_duration_seconds=10,
        requested=TemporalInterval(0, 10),
        stream_metadata=_video_metadata(),
        source_selection={"video": ("video_decoder", "decoded_chunk")},
    )

    assert scope is not None
    assert scope.scope_kind == "full"
    assert scope.streams["video"].coverage_intervals == (
        TemporalInterval(0, 10),
    )
    assert scope.processed_duration_seconds == 10


def test_temporal_scope_rejects_detector_as_video_stream_source():
    collector = CoverageEvidenceCollector()
    collector.add(_evidence("video", 0, 5, "motion"))
    result = collector.build(TemporalInterval(0, 10))

    with pytest.raises(ValueError, match="video_decoder"):
        build_temporal_scope(
            result,
            source_duration_seconds=10,
            requested=TemporalInterval(0, 10),
            stream_metadata=_video_metadata(),
            source_selection={"video": ("motion", "completed_chunk")},
        )


def test_temporal_scope_ignores_multiple_task_audio_producers():
    collector = CoverageEvidenceCollector()
    collector.add(_evidence("video", 0, 10, "video_decoder"))
    collector.add(_evidence("audio", 0, 5, "transcript"))
    collector.add(_evidence("audio", 5, 10, "audio_classifier"))
    result = collector.build(TemporalInterval(0, 10))

    scope = build_temporal_scope(
        result,
        source_duration_seconds=10,
        requested=TemporalInterval(0, 10),
        stream_metadata=_video_metadata(),
    )

    assert scope is not None
    assert scope.scope_kind == "full"
    assert set(scope.streams) == {"video"}
    assert scope.processed_duration_seconds == 10



def test_temporal_scope_ignores_task_audio_and_video_evidence_when_decoder_exists():
    collector = CoverageEvidenceCollector()
    collector.add(_evidence("video", 0, 10, "video_decoder"))
    collector.add(_evidence("video", 0, 4, "motion"))
    collector.add(_evidence("video", 4, 10, "objects"))
    collector.add(_evidence("audio", 0, 10, "transcript"))
    result = collector.build(TemporalInterval(0, 10))

    scope = build_temporal_scope(
        result,
        source_duration_seconds=10,
        requested=TemporalInterval(0, 10),
        stream_metadata=_video_metadata(),
    )

    assert scope is not None
    assert scope.scope_kind == "full"
    assert set(scope.streams) == {"video"}
    assert scope.processed_duration_seconds == 10


def test_temporal_scope_includes_audio_only_with_dedicated_decode_evidence():
    collector = CoverageEvidenceCollector()
    collector.add(_evidence("video", 0, 10, "video_decoder"))
    collector.add(_evidence("audio", 0, 10, "audio_decoder"))
    result = collector.build(TemporalInterval(0, 10))

    metadata = _video_metadata()
    metadata["audio"] = {
        "method": "sequential_audio_decode",
        "measured": True,
        "sample_rate_hz": 48000,
    }

    scope = build_temporal_scope(
        result,
        source_duration_seconds=10,
        requested=TemporalInterval(0, 10),
        stream_metadata=metadata,
        source_selection={
            "video": ("video_decoder", "decoded_chunk"),
            "audio": ("audio_decoder", "decoded_chunk"),
        },
    )

    assert scope is not None
    assert set(scope.streams) == {"video", "audio"}



def test_recorder_result_is_attached_to_snapshot_with_decoder_only_scope(tmp_path):
    from modules.mototurismo.analysis.coverage_recorder import (
        CoverageEvidenceRecorder,
    )

    database_path = tmp_path / "recorder-snapshot.sqlite3"
    video_path = tmp_path / "ride-with-coverage.mp4"
    video_path.write_bytes(b"video-with-coverage")
    recorder = CoverageEvidenceRecorder(
        database_path=database_path,
        run_id="snapshot-run",
    )

    recorder.callback(video_path, _evidence("video", 0, 10, "video_decoder"))
    recorder.callback(video_path, _evidence("video", 0, 4, "motion"))
    recorder.callback(video_path, _evidence("audio", 0, 10, "transcript"))

    result = persist_cached_analysis(
        recorder.connection,
        _Cache(),
        video_path,
        payload_dir=tmp_path / "snapshots",
        video_metadata={"duration": 10.0, "fps": 30.0},
        coverage_run_id=recorder.run_id,
        coverage_stream_metadata={
            "video": {
                "method": "sequential_pyav_pts_decode",
                "measured": True,
                "frame_rate_mode": "cfr",
                "boundary_resolution_seconds": 0.1,
                "first_pts_seconds": 0.0,
                "last_pts_seconds": 9.9,
            }
        },
    )
    snapshot = AnalysisSnapshotRepository(recorder.connection).get(
        result.snapshot_id
    )

    assert snapshot.coverage_run_id == "snapshot-run"
    assert snapshot.coverage_result is not None
    assert len(snapshot.coverage_result.evidence) == 3
    assert snapshot.temporal_scope is not None
    assert snapshot.scope_kind == "full"
    assert set(snapshot.temporal_scope.streams) == {"video"}
    assert snapshot.temporal_scope.streams["video"].coverage_intervals == (
        TemporalInterval(0, 10),
    )
    # Task evidence remains auditable in CoverageResult but cannot widen
    # or supplement the decoder-derived stream scope.
    assert ("video", "motion", "completed_chunk") in (
        snapshot.coverage_result.coverage_by_source
    )
    assert ("audio", "transcript", "completed_chunk") in (
        snapshot.coverage_result.coverage_by_source
    )

    recorder.close()

    reopened = connect_database(database_path)
    try:
        restored = AnalysisSnapshotRepository(reopened).get(result.snapshot_id)
        assert restored.coverage_run_id == "snapshot-run"
        assert restored.coverage_result.to_dict() == (
            snapshot.coverage_result.to_dict()
        )
        assert restored.temporal_scope.to_dict() == (
            snapshot.temporal_scope.to_dict()
        )
    finally:
        reopened.close()


def test_real_pyav_decode_flows_through_recorder_into_snapshot(tmp_path):
    import av
    import numpy as np

    from modules.media.video_coverage import decode_video_coverage
    from modules.mototurismo.analysis.coverage_recorder import (
        CoverageEvidenceRecorder,
    )

    video_path = tmp_path / "real-decoder-snapshot.mkv"
    encoded = av.open(str(video_path), mode="w")
    stream = encoded.add_stream("mpeg4", rate=10)
    stream.width = 64
    stream.height = 48
    stream.pix_fmt = "yuv420p"
    for index in range(20):
        pixels = np.full((48, 64, 3), index * 7, dtype=np.uint8)
        frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
        for packet in stream.encode(frame):
            encoded.mux(packet)
    for packet in stream.encode():
        encoded.mux(packet)
    encoded.close()

    database_path = tmp_path / "real-decoder-snapshot.sqlite3"
    recorder = CoverageEvidenceRecorder(
        database_path=database_path,
        run_id="pyav-snapshot-run",
    )
    try:
        summary = decode_video_coverage(
            str(video_path),
            on_chunk_completed=lambda item: recorder.callback(video_path, item),
            chunk_seconds=0.5,
        )
        assert summary.frame_count == 20
        assert summary.evidence_count > 1

        # A semantic detector can contribute task evidence without expanding
        # the stream-level scope established by the sequential decoder.
        recorder.callback(
            video_path,
            _evidence("video", 0, 0.5, "motion"),
        )

        result = persist_cached_analysis(
            recorder.connection,
            _Cache(),
            video_path,
            payload_dir=tmp_path / "snapshots",
            video_metadata={"duration": summary.duration_seconds, "fps": 10.0},
            coverage_run_id=recorder.run_id,
            coverage_stream_metadata={
                "video": {
                    "method": "sequential_pyav_pts_decode",
                    "measured": True,
                }
            },
        )
        snapshot = AnalysisSnapshotRepository(recorder.connection).get(
            result.snapshot_id
        )

        assert snapshot.coverage_run_id == "pyav-snapshot-run"
        assert snapshot.coverage_result is not None
        assert len(snapshot.coverage_result.evidence) == (
            summary.evidence_count + 1
        )
        assert snapshot.temporal_scope is not None
        assert set(snapshot.temporal_scope.streams) == {"video"}
        assert snapshot.temporal_scope.streams["video"].coverage_intervals
        assert ("video", "motion", "completed_chunk") in (
            snapshot.coverage_result.coverage_by_source
        )
    finally:
        recorder.close()

    reopened = connect_database(database_path)
    try:
        restored = AnalysisSnapshotRepository(reopened).get(result.snapshot_id)
        assert restored.coverage_result.to_dict() == (
            snapshot.coverage_result.to_dict()
        )
        assert restored.temporal_scope.to_dict() == (
            snapshot.temporal_scope.to_dict()
        )
    finally:
        reopened.close()
