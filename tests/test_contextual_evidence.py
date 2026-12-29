import pytest

from modules.media.contextual_evidence import build_contextual_evidence


def test_contextual_evidence_applies_source_video_offset_once():
    records = build_contextual_evidence(
        scenes=[(1.0, 4.0)],
        motion_peaks=[2.5],
        motion_stops=[3.0],
        time_offset_seconds=60.0,
    )

    assert [(item["event_type"], item["timestamp_seconds"])
            for item in records] == [
        ("motion_peak", 62.5),
        ("scene", 62.5),
        ("motion_stop", 63.0),
    ]
    assert all(item["state"] == "unknown" for item in records)
    assert all(item["confidence"] is None for item in records)
    scene = next(item for item in records if item["event_type"] == "scene")
    assert scene["scene_start_seconds"] == 61.0
    assert scene["scene_end_seconds"] == 64.0
    assert all(item["contextual_only"] for item in records)


def test_contextual_evidence_accepts_cached_scene_mappings():
    records = build_contextual_evidence(
        scenes=[{"start": 2, "end": 5}],
        motion_peaks=[1, float("nan"), -1, True],
    )

    assert len(records) == 2
    assert records[0]["event_type"] == "motion_peak"
    assert records[1]["event_type"] == "scene"


def test_contextual_evidence_rejects_invalid_offset():
    with pytest.raises(ValueError, match="time_offset_seconds"):
        build_contextual_evidence(time_offset_seconds=float("inf"))
