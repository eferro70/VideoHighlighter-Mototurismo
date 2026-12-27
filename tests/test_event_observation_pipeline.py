"""Positive detector observations and snapshot-safe event timeline serialization."""

import json

import pytest

from modules.media.event_timeline import (
    EventObservation,
    group_event_observations,
)
from object_recognition import (
    ObjectEventObservationCallbackError,
    _report_object_event_observations,
)


def test_object_detections_emit_timestamped_positive_observations():
    recorded = []
    count = _report_object_event_observations(
        recorded.append,
        ["car", "car", "person"],
        [
            (0, 0, 10, 10, 0.70),
            (0, 0, 10, 10, 0.92),
            (0, 0, 10, 10, 0.81),
        ],
        12.5,
        time_offset_seconds=30.0,
    )

    assert count == 2
    assert [(item.event_type, item.timestamp_seconds, item.confidence)
            for item in recorded] == [
        ("car", 42.5, 0.92),
        ("person", 42.5, 0.81),
    ]
    assert all(item.state == "present" for item in recorded)
    assert all(item.source == "object_detector" for item in recorded)


def test_no_detection_does_not_create_an_absence_observation():
    recorded = []
    assert _report_object_event_observations(
        recorded.append, [], [], 5.0
    ) == 0
    assert recorded == []


def test_invalid_detection_confidence_is_ignored():
    recorded = []
    assert _report_object_event_observations(
        recorded.append,
        ["car", "person"],
        [(0, 0, 1, 1, float("nan")), (0, 0, 1, 1, 1.2)],
        5.0,
    ) == 0
    assert recorded == []


def test_observation_callback_failure_is_not_silently_swallowed():
    def fail(_observation):
        raise OSError("database unavailable")

    with pytest.raises(ObjectEventObservationCallbackError, match="database unavailable"):
        _report_object_event_observations(
            fail, ["car"], [(0, 0, 1, 1, 0.9)], 5.0
        )


def test_event_timeline_round_trips_as_json_for_analysis_snapshot():
    observations = [
        EventObservation("fire", 0.0, "present", "human", 0.98),
        EventObservation("fire", 0.5, "present", "human", 0.87),
        EventObservation("fire", 1.0, "unknown", "human"),
        EventObservation("fire", 3.0, "present", "human", 0.25),
    ]
    candidates = group_event_observations(
        observations, max_gap_seconds=3.0
    )
    payload = {
        "schema": "mototurismo-event-timeline/1",
        "max_gap_seconds": 3.0,
        "observations": [item.to_dict() for item in observations],
        "candidates": [item.to_dict() for item in candidates],
    }

    decoded = json.loads(json.dumps(payload, allow_nan=False))
    restored = tuple(
        EventObservation.from_dict(item) for item in decoded["observations"]
    )
    restored_candidates = group_event_observations(
        restored, max_gap_seconds=decoded["max_gap_seconds"]
    )

    assert restored == tuple(observations)
    assert len(restored_candidates) == 1
    # The first interval has no intermediate observation; the next one is
    # explicitly marked unknown and must survive the JSON round trip.
    assert [gap.kind for gap in restored_candidates[0].gaps] == [
        "unobserved", "unknown"
    ]
    assert restored_candidates[0].detections[-1].confidence == 0.25
    assert decoded["candidates"][0]["span_seconds"] == 3.0
