import hashlib
import json
from copy import deepcopy
from types import SimpleNamespace

from modules.mototurismo.analysis.callback import deliver_analysis_callback
from modules.mototurismo.analysis.snapshot_service import (
    persist_cached_analysis,
)
from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.repositories.analysis_snapshots import (
    AnalysisSnapshotRepository,
)


class MemoryCache:
    def __init__(self, data):
        self.data = deepcopy(data)
        self.load_calls = 0

    def load(self, video_path, params=None):
        self.load_calls += 1
        return deepcopy(self.data)


def test_analysis_snapshot_survives_database_restart_without_reanalysis(
    tmp_path,
):
    db_path = tmp_path / "library.sqlite3"
    video_path = tmp_path / "synthetic-video.mp4"
    payload_dir = tmp_path / "snapshots"

    video_path.write_bytes(b"synthetic-video-content")

    analysis_data = {
        "cache_complete": True,
        "pipeline_version": "e2e-test-1.0",
        "analysis_signature": "e2e-signature",
        "analysis_parameters": {"sample_rate": 5},
        "video_metadata": {"duration": 12.0, "fps": 30.0},
        "transcript": {
            "segments": [
                {"start": 1.0, "end": 2.0, "text": "Trecho de teste"}
            ],
            "language": "pt",
            "cached_full_transcript": True,
        },
        "objects": [{"label": "motorcycle"}],
        "actions": [],
        "actions_all": [],
        "scenes": [{"start": 0.0, "end": 12.0}],
        "motion_events": [],
        "motion_peaks": [],
        "audio": {"peaks": [], "waveform": None},
    }

    analysis_runs = 0
    cache = MemoryCache(analysis_data)

    def produce_analysis():
        nonlocal analysis_runs
        analysis_runs += 1
        return deepcopy(analysis_data)

    connection = connect_database(db_path)

    try:
        # Simula a execução da análise.
        produced_data = produce_analysis()

        # O callback real entrega a análise ao serviço de persistência.
        def persist_callback(
            video_path,
            analysis_data,
            analysis_parameters,
            from_cache,
        ):
            assert from_cache is False
            cache.data = deepcopy(analysis_data)

            persist_cached_analysis(
                connection,
                cache,
                video_path,
                payload_dir=payload_dir,
                required_coverage=("transcript",),
            )

        deliver_analysis_callback(
            callback=persist_callback,
            video_path=str(video_path),
            analysis_data=produced_data,
            analysis_parameters=analysis_data["analysis_parameters"],
            from_cache=False,
        )

        assert analysis_runs == 1
        assert cache.load_calls == 1

        snapshot = connection.execute(
            """
            SELECT id
            FROM analysis_snapshots
            """
        ).fetchone()

        assert snapshot is not None
        snapshot_id = snapshot["id"]

    finally:
        connection.close()

    # Simula o reinício: abre novamente o mesmo banco.
    reopened = connect_database(db_path)

    try:
        snapshots = AnalysisSnapshotRepository(reopened)

        restored = snapshots.get(snapshot_id)
        assert restored is not None
        assert restored.status == "completed"
        assert restored.validation_state == "validated"

        active = snapshots.active_for_video(restored.video_id)
        assert active is not None
        assert active.id == snapshot_id

        # Confirma a integridade do arquivo persistido.
        assert snapshots.payload_integrity(snapshot_id) == "intact"

        # Recupera o conteúdo sem consultar o cache ou executar análise.
        payload = json.loads(
            open(restored.payload_ref, encoding="utf-8").read()
        )

        assert payload["snapshot_id"] == snapshot_id
        assert payload["video_id"] == restored.video_id
        assert payload["payload"]["pipeline_version"] == "e2e-test-1.0"
        assert payload["payload"]["transcript"]["segments"][0]["text"] == (
            "Trecho de teste"
        )
        assert payload["payload"]["objects"] == [
            {"label": "motorcycle"}
        ]

        # A recuperação não executou novamente a análise nem consultou o cache.
        assert analysis_runs == 1
        assert cache.load_calls == 1

    finally:
        reopened.close()


def test_real_pipeline_cache_snapshot_survives_database_restart(
    tmp_path, monkeypatch,
):
    import pipeline
    from modules.media.video_cache import (
        VideoAnalysisCache,
        build_analysis_cache_params,
    )
    from modules.mototurismo.library.repositories.video_assets import (
        VideoAssetRepository,
    )
    from modules.system import app_paths, device_utils

    video_path = tmp_path / "synthetic-video.mp4"
    video_bytes = b"synthetic-video-content-for-cache-e2e"
    video_path.write_bytes(video_bytes)
    cache_dir = tmp_path / "analysis-cache"
    payload_dir = tmp_path / "snapshots"
    db_path = tmp_path / "library.sqlite3"

    gui_config = {
        "use_cache": True,
        "force_reprocess": False,
        "cache_dir": str(cache_dir),
        "use_time_range": False,
        "use_transcript": False,
        "interesting_actions": [],
        "highlight_objects": [],
        "scene_points": 0,
        "motion_event_points": 0,
        "motion_peak_points": 0,
        "motion_stop_points": 0,
        "audio_peak_points": 0,
        "loudness_burst_points": 0,
        "action_points": 0,
        "object_points": 0,
        "beginning_points": 0,
        "ending_points": 0,
        "report_only": True,
    }
    duration = 12.0
    fps = 30.0
    sample_rate = 5
    params = build_analysis_cache_params(
        gui_config=gui_config,
        config={},
        sample_rate=sample_rate,
        video_duration=duration,
    )
    cache = VideoAnalysisCache(cache_dir=str(cache_dir))
    cached_analysis = {
        "pipeline_version": "1.0",
        "video_metadata": {
            "duration": duration,
            "fps": fps,
            "width": 16,
            "height": 16,
        },
        "transcript": {
            "segments": [
                {"start": 1.0, "end": 2.0, "text": "Cache de integração"}
            ],
            "language": "pt",
            "cached_full_transcript": True,
            "keyword_filtered": False,
        },
        "objects": [
            {"timestamp": 3, "objects": ["custom-example"], "count": 1}
        ],
        "actions": [],
        "actions_all": [],
        "scenes": [{"start": 0.0, "end": duration}],
        "motion_events": [3.0],
        "motion_peaks": [4.0],
        "event_timeline": {
            "schema": "mototurismo-event-timeline/1",
            "max_gap_seconds": 2.0,
            "observations": [
                {"event_type": "fire", "timestamp_seconds": 3.0, "state": "present", "source": "object_detector", "confidence": 0.94},
                {"event_type": "fire", "timestamp_seconds": 3.5, "state": "unknown", "source": "object_detector", "confidence": None},
                {"event_type": "fire", "timestamp_seconds": 4.0, "state": "present", "source": "object_detector", "confidence": 0.88},
            ],
            "contextual_evidence": [
                {
                    "event_type": "audio_peak",
                    "source": "audio_peak_detection",
                    "timestamp_seconds": 3.25,
                    "state": "unknown",
                    "confidence": None,
                    "contextual_only": True,
                    "signal": "audio_peak",
                },
                {
                    "event_type": "loudness_burst",
                    "source": "loudness_analysis",
                    "timestamp_seconds": 3.5,
                    "state": "unknown",
                    "confidence": None,
                    "contextual_only": True,
                    "signal": "loudness_burst",
                    "context_start_seconds": 2.5,
                    "context_end_seconds": 4.5,
                    "z_score": 2.7,
                    "runs": 2,
                    "overlap_start_seconds": 3.0,
                    "overlap_end_seconds": 4.0,
                },
                {
                    "event_type": "motion_peak",
                    "source": "motion_analysis",
                    "timestamp_seconds": 4.0,
                    "state": "unknown",
                    "confidence": None,
                    "contextual_only": True,
                    "signal": "motion_peak",
                },
                {
                    "event_type": "scene",
                    "source": "scene_detection",
                    "timestamp_seconds": 6.0,
                    "state": "unknown",
                    "confidence": None,
                    "contextual_only": True,
                    "scene_start_seconds": 0.0,
                    "scene_end_seconds": 12.0,
                },
            ],
            "candidates": [
                {
                    "event_type": "fire",
                    "source": "object_detector",
                    "observations": [
                        {"event_type": "fire", "timestamp_seconds": 3.0, "state": "present", "source": "object_detector", "confidence": 0.94},
                        {"event_type": "fire", "timestamp_seconds": 3.5, "state": "unknown", "source": "object_detector", "confidence": None},
                        {"event_type": "fire", "timestamp_seconds": 4.0, "state": "present", "source": "object_detector", "confidence": 0.88},
                    ],
                    "detections": [
                        {"event_type": "fire", "timestamp_seconds": 3.0, "state": "present", "source": "object_detector", "confidence": 0.94},
                        {"event_type": "fire", "timestamp_seconds": 4.0, "state": "present", "source": "object_detector", "confidence": 0.88},
                    ],
                    "gaps": [
                        {
                            "start_seconds": 3.0,
                            "end_seconds": 4.0,
                            "kind": "unknown",
                            "observations": [
                                {"event_type": "fire", "timestamp_seconds": 3.5, "state": "unknown", "source": "object_detector", "confidence": None}
                            ],
                        }
                    ],
                    "first_seen_seconds": 3.0,
                    "last_seen_seconds": 4.0,
                    "span_seconds": 1.0,
                }
            ],
        },
        "motion_curve": None,
        "motion_stops": [],
        "audio": {
            "peaks": [3.25],
            "waveform": [0.0, 0.25, 0.0],
            "loudness_bursts": [
                {
                    "start": 2.5,
                    "end": 4.5,
                    "peak_second": 3.5,
                    "z": 2.7,
                    "runs": 2,
                }
            ],
            "loudness_levels": [],
        },
    }
    cache.save(str(video_path), cached_analysis, params=params)

    class SyntheticVideoCapture:
        def get(self, property_id):
            if property_id == pipeline.cv2.CAP_PROP_FPS:
                return fps
            if property_id == pipeline.cv2.CAP_PROP_FRAME_COUNT:
                return duration * fps
            return 0

        def release(self):
            pass

    video_reads = []

    def open_synthetic_video(path):
        video_reads.append(path)
        return SyntheticVideoCapture()

    monkeypatch.setattr(
        pipeline.cv2, "VideoCapture", open_synthetic_video, raising=False
    )
    monkeypatch.setattr(
        pipeline, "get_video_duration", lambda _path, log_fn=print: duration
    )
    monkeypatch.setattr(pipeline, "_ollama_preflight", lambda _config: [])
    monkeypatch.setattr(
        pipeline.ffmpeg_tools, "ensure_ffmpeg_on_path", lambda _log_fn=print: None
    )
    monkeypatch.setattr(
        app_paths, "config_path", lambda _filename="config.yaml": str(
            tmp_path / "missing-config.yaml"
        )
    )
    monkeypatch.setattr(
        app_paths, "composition_rules_path",
        lambda: str(tmp_path / "missing-composition-rules.yaml"),
    )
    monkeypatch.setattr(
        device_utils,
        "detect_best_device",
        lambda log_fn=print: SimpleNamespace(
            gpu_available=False,
            yolo_pt_device="cpu",
            onnx_dml_yolo=False,
            openvino_device="CPU",
        ),
    )

    detector_initializations = []

    def initialize_detector(**_kwargs):
        detector_initializations.append(True)
        return None, []

    monkeypatch.setattr(
        "modules.vision.detection_backend.build_object_detector",
        initialize_detector,
    )

    forbidden_calls = []

    def fail_if_analysis_runs(name):
        def unexpected(*_args, **_kwargs):
            forbidden_calls.append(name)
            raise AssertionError(f"Cached pipeline unexpectedly ran {name}")

        return unexpected

    monkeypatch.setattr(
        pipeline, "collect_analysis_data", fail_if_analysis_runs("analysis")
    )
    monkeypatch.setattr(
        pipeline, "get_transcript_segments",
        fail_if_analysis_runs("transcription"),
    )
    monkeypatch.setattr(
        pipeline, "detect_scenes_motion_optimized",
        fail_if_analysis_runs("motion detection"),
    )
    monkeypatch.setattr(
        pipeline, "extract_audio_peaks",
        fail_if_analysis_runs("audio peak detection"),
    )
    monkeypatch.setattr(
        "modules.audio.audio_peaks.extract_waveform_data",
        fail_if_analysis_runs("waveform extraction"),
    )
    monkeypatch.setattr(
        "modules.audio.loudness_bursts.detect",
        fail_if_analysis_runs("loudness analysis"),
    )
    monkeypatch.setattr(
        pipeline, "run_object_detection_single",
        fail_if_analysis_runs("object detection"),
    )
    monkeypatch.setattr(
        "modules.vision.action_siglip.run_action_detection_siglip",
        fail_if_analysis_runs("action detection"),
    )

    # Keep the cache implementation real while routing the pipeline to the
    # exact instance seeded above, so its hit counters prove cache acceptance.
    monkeypatch.setattr(pipeline, "VideoAnalysisCache", lambda **_kwargs: cache)

    connection = connect_database(db_path)
    callback_calls = []
    callback_results = []
    pipeline_logs = []

    def persist_callback(
        video_path,
        analysis_data,
        analysis_parameters,
        from_cache,
    ):
        callback_calls.append(
            (video_path, deepcopy(analysis_data), analysis_parameters, from_cache)
        )
        assert from_cache is True
        assert analysis_data["transcript"] == cached_analysis["transcript"]
        callback_results.append(
            persist_cached_analysis(
                connection,
                cache,
                video_path,
                payload_dir=payload_dir,
                cache_params=analysis_parameters,
                required_coverage=("transcript",),
            )
        )

    try:
        result = pipeline.run_highlighter(
            str(video_path),
            sample_rate=sample_rate,
            gui_config=gui_config,
            log_fn=lambda *args: pipeline_logs.append(
                " ".join(str(arg) for arg in args)
            ),
            analysis_callback=persist_callback,
        )
        assert result is not None
        assert any("Loaded from cache (" in entry for entry in pipeline_logs)
        assert len(callback_calls) == 1
        assert callback_calls[0][3] is True
        assert callback_calls[0][1]["event_timeline"] == cached_analysis["event_timeline"]
        assert len(callback_results) == 1
        assert cache.stats["hits"] == 2  # pipeline read + persistence read
        assert cache.stats["misses"] == 0
        assert cache.stats["saves"] == 2  # initial save + contextual timeline enrichment
        assert detector_initializations == [True]
        assert forbidden_calls == []
        assert video_reads == [str(video_path)]

        persisted = callback_results[0]
        expected_fingerprint = (
            "sha256:" + hashlib.sha256(video_bytes).hexdigest()
        )
        assert persisted.source_fingerprint == expected_fingerprint
        snapshot_id = persisted.snapshot_id
    finally:
        connection.close()

    reopened = connect_database(db_path)
    try:
        snapshots = AnalysisSnapshotRepository(reopened)
        videos = VideoAssetRepository(reopened)

        restored = snapshots.get(snapshot_id)
        assert restored is not None
        assert restored.status == "completed"
        assert restored.validation_state == "validated"
        assert restored.source_fingerprint == expected_fingerprint
        assert restored.content_checksum is not None

        asset = videos.get(restored.video_id)
        assert asset is not None
        assert asset.content_fingerprint == expected_fingerprint
        assert asset.active_snapshot_id == snapshot_id

        active = snapshots.active_for_video(restored.video_id)
        assert active is not None
        assert active.id == snapshot_id
        assert snapshots.payload_integrity(snapshot_id) == "intact"

        payload_bytes = open(restored.payload_ref, "rb").read()
        assert hashlib.sha256(payload_bytes).hexdigest() == (
            restored.content_checksum
        )
        payload = json.loads(payload_bytes.decode("utf-8"))
        assert payload["source"]["content_fingerprint"] == expected_fingerprint
        assert payload["payload"]["pipeline_version"] == "1.0"
        assert payload["payload"]["transcript"] == cached_analysis["transcript"]
        assert payload["payload"]["objects"] == cached_analysis["objects"]
        assert payload["payload"]["motion_peaks"] == cached_analysis["motion_peaks"]
        assert payload["payload"]["event_timeline"] == cached_analysis["event_timeline"]
        assert payload["payload"]["event_timeline"]["candidates"][0]["gaps"][0]["kind"] == "unknown"

        assert len(callback_calls) == 1
        assert forbidden_calls == []
        assert cache.stats["hits"] == 2
        assert cache.stats["saves"] == 2  # initial save + contextual timeline enrichment
    finally:
        reopened.close()
