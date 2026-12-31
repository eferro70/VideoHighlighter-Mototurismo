import pytest

from modules.media.event_timeline import (
    EventObservation,
    group_event_observations,
)


def obs(timestamp, state="present", *, event="fire", source="human",
        confidence=None):
    return EventObservation(
        event_type=event,
        timestamp_seconds=timestamp,
        state=state,
        source=source,
        confidence=confidence,
    )


def test_groups_sightings_across_occlusion_without_claiming_continuity():
    observations = [
        obs(0.0),
        obs(0.5),
        obs(1.0),
        obs(1.5),
        obs(2.0, "occluded"),
        obs(2.5, "occluded"),
        obs(3.0),
    ]

    candidates = group_event_observations(
        observations, max_gap_seconds=2.0
    )

    assert len(candidates) == 1
    candidate = candidates[0]
    assert [item.timestamp_seconds for item in candidate.detections] == [
        0.0, 0.5, 1.0, 1.5, 3.0
    ]
    assert candidate.gaps[-1].kind == "occluded"
    assert [item.state for item in candidate.gaps[-1].observations] == [
        "occluded", "occluded"
    ]
    assert candidate.first_seen_seconds == 0.0
    assert candidate.last_seen_seconds == 3.0
    assert candidate.span_seconds == 3.0
    assert all(item.state != "present" for item in candidate.gaps[-1].observations)


def test_groups_fire_reference_windows_and_preserves_weak_last_sighting():
    observations = [
        *(obs(frame / 5) for frame in range(8)),
        obs(3.2),
        obs(3.4),
        obs(3.6, confidence=0.25),
    ]

    candidates = group_event_observations(
        observations, max_gap_seconds=2.0
    )

    assert len(candidates) == 1
    candidate = candidates[0]
    assert len(candidate.detections) == 11
    assert candidate.first_seen_seconds == 0.0
    assert candidate.last_seen_seconds == 3.6
    assert candidate.detections[-1].confidence == 0.25
    # The first gap spans the unannotated interval between the two sighting
    # windows. The final pair also has its own short unobserved gap.
    long_gap = next(
        gap for gap in candidate.gaps
        if gap.start_seconds == pytest.approx(1.4)
    )
    assert long_gap.kind == "unobserved"
    assert long_gap.end_seconds == pytest.approx(3.2)
    assert long_gap.observations == ()
    assert candidate.gaps[-1].start_seconds == pytest.approx(3.4)
    assert candidate.gaps[-1].end_seconds == pytest.approx(3.6)


def test_explicit_absence_splits_candidates():
    observations = [
        obs(0.0),
        obs(0.5, "absent"),
        obs(1.0),
    ]

    candidates = group_event_observations(
        observations, max_gap_seconds=2.0
    )

    assert len(candidates) == 2
    assert [item.first_seen_seconds for item in candidates] == [0.0, 1.0]
    assert candidates[0].observations == (observations[0], observations[1])


def test_unknown_gap_is_retained_but_not_counted_as_detection():
    observations = [
        obs(1.0),
        obs(1.5, "unknown"),
        obs(2.0),
    ]

    candidate, = group_event_observations(
        observations, max_gap_seconds=1.0
    )

    assert len(candidate.detections) == 2
    assert candidate.gaps[0].kind == "unknown"
    assert candidate.gaps[0].observations == (observations[1],)


def test_long_gap_splits_candidates_even_when_marked_occluded():
    observations = [
        obs(0.0),
        obs(1.0, "occluded"),
        obs(5.0),
    ]

    candidates = group_event_observations(
        observations, max_gap_seconds=2.0
    )

    assert len(candidates) == 2


def test_groups_different_sources_and_event_types_independently():
    observations = [
        obs(0.0, source="detector_a"),
        obs(0.5, source="detector_b"),
        obs(1.0, event="smoke", source="detector_a"),
    ]

    candidates = group_event_observations(
        observations, max_gap_seconds=2.0
    )

    assert {(item.event_type, item.source) for item in candidates} == {
        ("fire", "detector_a"),
        ("fire", "detector_b"),
        ("smoke", "detector_a"),
    }


@pytest.mark.parametrize(
    "max_gap", [-1, 0, float("nan"), float("inf"), True, 5.01, 10_000]
)
def test_rejects_invalid_max_gap(max_gap):
    with pytest.raises((TypeError, ValueError)):
        group_event_observations([], max_gap_seconds=max_gap)


@pytest.mark.parametrize("state", ["maybe", "", None])
def test_rejects_invalid_observation_state(state):
    with pytest.raises(ValueError):
        obs(0.0, state)


@pytest.mark.parametrize("confidence", [-0.1, 1.1, float("nan"), True])
def test_rejects_invalid_confidence(confidence):
    with pytest.raises((TypeError, ValueError)):
        obs(0.0, confidence=confidence)


def test_rejects_duplicate_timestamps_for_same_event_and_source():
    with pytest.raises(ValueError, match="unique timestamps"):
        group_event_observations(
            [obs(1.0), obs(1.0)], max_gap_seconds=1.0
        )


def test_observation_evidence_metadata_round_trips_without_breaking_legacy_payloads():
    observation = EventObservation(
        event_type="fire",
        timestamp_seconds=12.0,
        state="present",
        source="transcript_rule",
        evidence_text="There are flames coming from that vehicle.",
        matched_phrase="flames coming from",
        evidence_start_seconds=11.5,
        evidence_end_seconds=12.5,
    )

    restored = EventObservation.from_dict(observation.to_dict())
    assert restored == observation

    legacy = {
        "event_type": "fire",
        "timestamp_seconds": 12.0,
        "state": "present",
        "source": "human",
        "confidence": None,
    }
    assert EventObservation.from_dict(legacy).to_dict() == legacy


@pytest.mark.parametrize(
    "kwargs",
    [
        {"evidence_start_seconds": 2.0},
        {"evidence_end_seconds": 2.0},
        {"evidence_start_seconds": 3.0, "evidence_end_seconds": 2.0},
    ],
)
def test_observation_rejects_invalid_evidence_interval(kwargs):
    with pytest.raises(ValueError):
        EventObservation(
            event_type="fire", timestamp_seconds=2.0, state="present",
            source="transcript_rule", **kwargs
        )


def test_event_candidate_span_is_not_visible_duration():
    candidate, = group_event_observations(
        [obs(0.0), obs(3.0)], max_gap_seconds=3.0
    )

    assert candidate.span_seconds == 3.0
    assert candidate.gaps[0].kind == "unobserved"
    assert len(candidate.detections) == 2
