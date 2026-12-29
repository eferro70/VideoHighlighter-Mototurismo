"""Positive detector observations and snapshot-safe event timeline serialization."""

import json

import numpy as np
import pytest

import object_recognition as object_recognition_module

from modules.media.event_timeline import (
    EventObservation,
    group_event_observations,
)
from object_recognition import (
    ObjectEventObservationCallbackError,
    _report_object_event_observations,
)
from modules.vision.action_siglip import (
    ActionEventObservationCallbackError,
    _report_action_event_observations,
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




def test_action_detections_emit_deduplicated_timestamped_observations():
    recorded = []
    count = _report_action_event_observations(
        recorded.append,
        [
            (1.0, 10, 0, 0.72, "riding motorcycle"),
            (1.0, 10, 0, 0.91, "riding motorcycle"),
            (2.5, 25, 0, 0.83, "turning"),
            (3.0, 30, 0, float("nan"), "braking"),
            (4.0, 40, 0, 1.2, "braking"),
            (5.0, 50, 0, 0.9, ""),
        ],
        time_offset_seconds=30.0,
    )

    assert count == 2
    assert [
        (item.event_type, item.timestamp_seconds, item.state,
         item.source, item.confidence)
        for item in recorded
    ] == [
        ("riding motorcycle", 31.0, "present", "action_recognition", 0.91),
        ("turning", 32.5, "present", "action_recognition", 0.83),
    ]


def test_action_observation_callback_failure_is_not_silently_swallowed():
    def fail(_observation):
        raise OSError("timeline unavailable")

    with pytest.raises(
        ActionEventObservationCallbackError, match="timeline unavailable"
    ):
        _report_action_event_observations(
            fail, [(1.0, 10, 0, 0.9, "turning")]
        )


def test_action_observation_without_callback_is_noop():
    assert _report_action_event_observations(
        None, [(1.0, 10, 0, 0.9, "turning")]
    ) == 0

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


def test_single_detector_emits_observations_into_temporal_grouping(monkeypatch, tmp_path):
    class FakeCapture:
        def __init__(self, _path):
            self.frames = [
                np.full((2, 2, 3), index, dtype=np.uint8)
                for index in range(3)
            ]
            self.index = -1

        def isOpened(self):
            return True

        def get(self, prop):
            if prop == object_recognition_module.cv2.CAP_PROP_FPS:
                return 1.0
            if prop == object_recognition_module.cv2.CAP_PROP_FRAME_COUNT:
                return len(self.frames)
            if prop == object_recognition_module.cv2.CAP_PROP_POS_MSEC:
                return self.index * 1000.0
            return 0

        def read(self):
            self.index += 1
            if self.index >= len(self.frames):
                return False, None
            return True, self.frames[self.index]

        def release(self):
            pass

    def fake_detect(frame, _model, _highlight_objects, _draw_boxes,
                    confidence_threshold, device):
        del confidence_threshold, device
        frame_index = int(frame[0, 0, 0])
        if frame_index in (0, 2):
            return ["fire"], frame, [(0, 0, 2, 2, 0.9)]
        return [], frame, []

    monkeypatch.setattr(
        object_recognition_module.cv2, "VideoCapture", FakeCapture
    )
    monkeypatch.setattr(
        object_recognition_module, "detect_objects_in_frame", fake_detect
    )

    recorded = []
    detections, _bboxes = object_recognition_module.run_object_detection_single(
        "synthetic.mp4",
        model=object(),
        highlight_objects=["fire"],
        frame_skip=1,
        csv_output=str(tmp_path / "detections.csv"),
        event_observation_callback=recorded.append,
        time_offset_seconds=20.0,
    )

    assert detections == {0: ["fire"], 2: ["fire"]}
    assert [(item.event_type, item.timestamp_seconds, item.state)
            for item in recorded] == [
        ("fire", 20.0, "present"),
        ("fire", 22.0, "present"),
    ]

    candidates = group_event_observations(recorded, max_gap_seconds=3.0)
    assert len(candidates) == 1
    assert candidates[0].first_seen_seconds == 20.0
    assert candidates[0].last_seen_seconds == 22.0
    assert [gap.kind for gap in candidates[0].gaps] == ["unobserved"]
    assert candidates[0].gaps[0].observations == ()
