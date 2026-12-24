from copy import deepcopy

import pytest

from modules.mototurismo.analysis.cache_adapter import (
    SNAPSHOT_SCHEMA,
    adapt_cache_data,
)


@pytest.fixture
def cache_data():
    return {
        "cache_complete": True,
        "video_path": "/videos/viagem.mp4",
        "video_hash": "legacy-path-hash",
        "cached_at": "2026-12-24T10:00:00Z",
        "cache_version": "1.1",
        "analysis_signature": "abc123",
        "analysis_parameters": {"sample_rate": 5},
        "pipeline_version": "1.0",
        "video_metadata": {"duration": 120.0, "fps": 30.0},
        "transcript": {
            "segments": [],
            "language": "pt",
            "cached_full_transcript": True,
        },
        "objects": [],
        "actions": [],
        "actions_all": [],
        "scenes": [],
        "motion_events": [],
        "motion_peaks": [],
        "audio": {"peaks": [], "waveform": None},
    }


def test_adapts_complete_cache_without_changing_original(cache_data):
    original = deepcopy(cache_data)

    result = adapt_cache_data(
        cache_data,
        video_id="video-1",
        snapshot_id="snapshot-1",
        source_fingerprint="sha256:source",
    )

    envelope = result["envelope"]
    assert cache_data == original
    assert envelope["snapshot_schema"] == SNAPSHOT_SCHEMA
    assert envelope["snapshot_id"] == "snapshot-1"
    assert envelope["video_id"] == "video-1"
    assert envelope["source"]["content_fingerprint"] == "sha256:source"
    assert envelope["analysis"]["pipeline_version"] == "1.0"
    assert envelope["analysis"]["analysis_key"] == "abc123"
    assert envelope["payload"]["video_metadata"]["duration"] == 120.0


def test_does_not_copy_legacy_cache_envelope_into_payload(cache_data):
    result = adapt_cache_data(
        cache_data,
        video_id="video-1",
        snapshot_id="snapshot-1",
        source_fingerprint="sha256:source",
    )

    payload = result["envelope"]["payload"]
    assert "video_hash" not in payload
    assert "cache_complete" not in payload
    assert "analysis_signature" not in payload
    assert "analysis_parameters" not in payload


def test_reports_analysis_coverage(cache_data):
    result = adapt_cache_data(
        cache_data,
        video_id="video-1",
        snapshot_id="snapshot-1",
        source_fingerprint="sha256:source",
    )

    assert result["coverage"] == {
        "video_metadata": "complete",
        "transcript": "complete",
        "objects": "complete",
        "actions": "complete",
        "scenes": "complete",
        "motion": "complete",
        "audio": "complete",
    }


def test_reports_partial_transcript_and_missing_categories(cache_data):
    cache_data["transcript"]["cached_full_transcript"] = False
    del cache_data["objects"]
    del cache_data["actions"]
    del cache_data["actions_all"]
    del cache_data["scenes"]
    del cache_data["motion_events"]
    del cache_data["motion_peaks"]
    del cache_data["audio"]

    result = adapt_cache_data(
        cache_data,
        video_id="video-1",
        snapshot_id="snapshot-1",
        source_fingerprint="sha256:source",
    )

    assert result["coverage"]["transcript"] == "partial"
    assert result["coverage"]["objects"] == "not_available"
    assert result["coverage"]["actions"] == "not_available"
    assert result["coverage"]["scenes"] == "not_available"
    assert result["coverage"]["motion"] == "not_available"
    assert result["coverage"]["audio"] == "not_available"


def test_rejects_incomplete_cache(cache_data):
    cache_data["cache_complete"] = False

    with pytest.raises(ValueError, match="complete analysis caches"):
        adapt_cache_data(
            cache_data,
            video_id="video-1",
            snapshot_id="snapshot-1",
            source_fingerprint="sha256:source",
        )


def test_rejects_missing_pipeline_version(cache_data):
    del cache_data["pipeline_version"]

    with pytest.raises(ValueError, match="pipeline_version"):
        adapt_cache_data(
            cache_data,
            video_id="video-1",
            snapshot_id="snapshot-1",
            source_fingerprint="sha256:source",
        )


def test_rejects_non_finite_numbers(cache_data):
    cache_data["video_metadata"]["duration"] = float("nan")

    with pytest.raises(ValueError):
        adapt_cache_data(
            cache_data,
            video_id="video-1",
            snapshot_id="snapshot-1",
            source_fingerprint="sha256:source",
        )
