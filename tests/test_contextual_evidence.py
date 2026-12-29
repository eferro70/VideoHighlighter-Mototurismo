import pytest

from modules.media.contextual_evidence import build_contextual_evidence


def test_contextual_evidence_applies_source_video_offset_once():
    records = build_contextual_evidence(
        scenes=[(1.0, 4.0)],
        motion_peaks=[2.5],
        motion_stops=[3.0],
        audio_peaks=[2.75],
        loudness_bursts=[{
            "start": 1.5, "end": 3.5, "peak_second": 2.5,
            "z": 2.7, "runs": 2,
        }],
        time_offset_seconds=60.0,
    )

    by_type = {item["event_type"]: item for item in records}
    assert by_type["motion_peak"]["timestamp_seconds"] == 62.5
    assert by_type["scene"]["timestamp_seconds"] == 62.5
    assert by_type["motion_stop"]["timestamp_seconds"] == 63.0
    assert by_type["audio_peak"]["timestamp_seconds"] == 62.75
    burst = by_type["loudness_burst"]
    assert burst["timestamp_seconds"] == 62.5
    assert burst["context_start_seconds"] == 61.5
    assert burst["context_end_seconds"] == 63.5
    assert burst["z_score"] == 2.7
    assert burst["runs"] == 2
    assert all(item["state"] == "unknown" for item in records)
    assert all(item["confidence"] is None for item in records)
    assert all(item["contextual_only"] for item in records)


def test_contextual_evidence_accepts_cached_scene_mappings_and_filters_bad_audio():
    records = build_contextual_evidence(
        scenes=[{"start": 2, "end": 5}],
        motion_peaks=[1, float("nan"), -1, True],
        audio_peaks=[0.5, float("inf"), -1, True],
        loudness_bursts=[
            {"start": 1, "end": 2, "peak_second": 1.5},
            {"start": 3, "end": 3, "peak_second": 3},
            None,
        ],
    )

    assert len(records) == 4
    assert sum(item["event_type"] == "audio_peak" for item in records) == 1
    assert sum(item["event_type"] == "loudness_burst" for item in records) == 1
    assert sum(item["event_type"] == "scene" for item in records) == 1


def test_contextual_evidence_rejects_invalid_offset():
    with pytest.raises(ValueError, match="time_offset_seconds"):
        build_contextual_evidence(time_offset_seconds=float("inf"))


def test_contextual_evidence_rejects_non_sequence_audio_values():
    with pytest.raises(ValueError, match="audio_peak"):
        build_contextual_evidence(audio_peaks=1)
    with pytest.raises(ValueError, match="loudness_bursts"):
        build_contextual_evidence(loudness_bursts={})
