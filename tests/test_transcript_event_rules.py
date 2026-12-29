"""Tests for explicit, auditable transcript-to-event rules."""

import pytest

from modules.audio.transcript_event_rules import (
    generate_transcript_event_observations,
    normalize_transcript_event_rules,
)
from modules.media.video_cache import build_analysis_cache_params


def test_rules_require_explicit_multiword_phrases():
    with pytest.raises(ValueError, match="at least two words"):
        normalize_transcript_event_rules({"fire": ["fire"]})


def test_rules_validate_shape_and_deduplicate_phrases():
    assert normalize_transcript_event_rules({
        "fire": [" Vehicle on fire ", "vehicle   on fire"],
    }) == {"fire": ("vehicle on fire",)}

    with pytest.raises(TypeError):
        normalize_transcript_event_rules(["vehicle on fire"])


def test_only_configured_phrase_matches_create_observations():
    segments = [
        {"start": 1.0, "end": 2.0, "text": "I can see flames coming from the car."},
        {"start": 3.0, "end": 4.0, "text": "There is smoke."},
        {"start": 5.0, "end": 6.0, "text": "A vehicle is on fire!"},
        {"start": 7.0, "end": 8.0, "text": "The fire truck arrived."},
    ]

    observations = generate_transcript_event_observations(
        segments,
        {"fire": ["flames coming from", "vehicle is on fire"]},
        time_offset_seconds=30.0,
    )

    assert len(observations) == 2
    assert [
        (item.event_type, item.timestamp_seconds, item.source)
        for item in observations
    ] == [
        ("fire", 31.5, "transcript_rule"),
        ("fire", 35.5, "transcript_rule"),
    ]
    assert observations[0].evidence_text == "I can see flames coming from the car."
    assert observations[0].matched_phrase == "flames coming from"
    assert observations[0].evidence_start_seconds == 31.0
    assert observations[0].evidence_end_seconds == 32.0


def test_matching_is_case_insensitive_and_respects_word_boundaries():
    observations = generate_transcript_event_observations(
        [
            {"start": 0, "end": 1, "text": "VEHICLE ON FIRE."},
            {"start": 2, "end": 3, "text": "The vehicle on firetruck passed."},
        ],
        {"fire": ["vehicle on fire"]},
    )
    assert len(observations) == 1


def test_no_match_produces_no_positive_or_negative_observations():
    observations = generate_transcript_event_observations(
        [{"start": 0, "end": 1, "text": "A nice landscape."}],
        {"fire": ["vehicle on fire"]},
    )
    assert observations == ()


def test_duplicate_segment_timestamps_are_merged_for_grouping():
    observations = generate_transcript_event_observations(
        [
            {"start": 2, "end": 4, "text": "vehicle on fire"},
            {"start": 2, "end": 4, "text": "flames coming from vehicle"},
        ],
        {"fire": ["vehicle on fire", "flames coming from"]},
    )
    assert len(observations) == 1
    assert observations[0].matched_phrase == "vehicle on fire; flames coming from"
    assert observations[0].evidence_text == (
        "vehicle on fire | flames coming from vehicle"
    )


@pytest.mark.parametrize(
    "segment",
    [
        {"start": -1, "end": 1, "text": "vehicle on fire"},
        {"start": 2, "end": 1, "text": "vehicle on fire"},
        {"start": float("nan"), "end": 1, "text": "vehicle on fire"},
    ],
)
def test_invalid_segment_timing_is_rejected(segment):
    with pytest.raises(ValueError):
        generate_transcript_event_observations(
            [segment], {"fire": ["vehicle on fire"]}
        )


def test_transcript_rule_changes_invalidate_only_the_relevant_cache_signature():
    base = build_analysis_cache_params(
        gui_config={}, config={}, sample_rate=5, video_duration=60
    )
    configured = build_analysis_cache_params(
        gui_config={
            "transcript_event_rules": {
                "fire": ["vehicle on fire", "flames coming from"]
            }
        },
        config={}, sample_rate=5, video_duration=60
    )
    reordered = build_analysis_cache_params(
        gui_config={
            "transcript_event_rules": {
                "fire": ["FLAMES COMING FROM", "vehicle on fire"]
            }
        },
        config={}, sample_rate=5, video_duration=60
    )
    assert "transcript_event_rules" not in base
    assert configured["transcript_event_rules"] == reordered["transcript_event_rules"]
    assert configured != base


def test_nested_config_can_supply_transcript_event_rules():
    params = build_analysis_cache_params(
        gui_config={},
        config={"transcript": {"event_rules": {"fire": ["vehicle on fire"]}}},
        sample_rate=5,
        video_duration=60,
    )
    assert params["transcript_event_rules"] == {"fire": ["vehicle on fire"]}
