import pytest

from modules.media.event_timeline import EventObservation, group_event_observations
from modules.mototurismo.library.temporal_scope import (
    TemporalInterval, TemporalScope, TemporalStreamScope,
)
from modules.mototurismo.moments.candidate_generator import generate_moment_proposals


def _scope(end=30.0):
    return TemporalScope(
        schema_version=2,
        scope_kind="full",
        timebase="source_presentation_seconds",
        clock_origin="first_valid_video_pts",
        source_duration_seconds=end,
        requested=TemporalInterval(0.0, end),
        processed_duration_seconds=end,
        streams={"video": TemporalStreamScope(
            coverage_intervals=(TemporalInterval(0.0, end),), method="measured", measured=True
        )},
    )


def _candidate():
    observations = [
        EventObservation("fire", 5, "present", "object_detector", 0.91),
        EventObservation("fire", 7, "occluded", "object_detector", None),
        EventObservation("fire", 9, "present", "object_detector", 0.88),
    ]
    return group_event_observations(observations, max_gap_seconds=5)


def test_generates_proposal_from_positive_sightings_and_preserves_gap_evidence():
    result = generate_moment_proposals(
        _candidate(), temporal_scope=_scope(),
        category_map={"fire": ["incidentes", "estradas"]},
    )
    assert len(result.proposals) == 1
    proposal = result.proposals[0]
    assert (proposal.observed_start_seconds, proposal.observed_end_seconds) == (5, 9)
    assert proposal.categories == (
        ("incidentes", "primary"), ("estradas", "secondary")
    )
    assert [item["state"] for item in proposal.evidence] == [
        "present", "occluded", "present"
    ]
    assert proposal.confidence_band == "intermediate"
    assert result.withheld == ()


def test_transcript_text_and_phrase_survive_candidate_generation():
    observations = [
        EventObservation(
            "fire", 5, "present", "transcript_rule",
            evidence_text="I can see flames coming from the vehicle.",
            matched_phrase="flames coming from",
            evidence_start_seconds=4.5, evidence_end_seconds=5.5,
        ),
        EventObservation(
            "fire", 9, "present", "transcript_rule",
            evidence_text="The vehicle is on fire.",
            matched_phrase="vehicle is on fire",
            evidence_start_seconds=8.5, evidence_end_seconds=9.5,
        ),
    ]
    candidates = group_event_observations(observations, max_gap_seconds=5)
    result = generate_moment_proposals(
        candidates, temporal_scope=_scope(),
        category_map={"fire": "incidentes"},
    )

    assert len(result.proposals) == 1
    assert result.proposals[0].evidence[0]["evidence_text"] == (
        "I can see flames coming from the vehicle."
    )
    assert result.proposals[0].evidence[1]["matched_phrase"] == (
        "vehicle is on fire"
    )
    assert result.proposals[0].evidence[0]["evidence_start_seconds"] == 4.5


def test_does_not_guess_category_for_unmapped_object_class():
    result = generate_moment_proposals(
        _candidate(), temporal_scope=_scope(), category_map={}
    )
    assert result.proposals == ()
    assert result.withheld[0][1] == "unmapped_event_type"


def test_withholds_single_sighting_without_inventing_interval():
    candidate = group_event_observations(
        [EventObservation("fire", 5, "present", "object_detector", 0.9)],
        max_gap_seconds=2,
    )
    result = generate_moment_proposals(
        candidate, temporal_scope=_scope(), category_map={"fire": "incidentes"}
    )
    assert result.proposals == ()
    assert result.withheld[0][1] == "insufficient_temporal_extent"


def test_withholds_when_temporal_scope_is_unknown():
    result = generate_moment_proposals(
        _candidate(), temporal_scope=None, category_map={"fire": "incidentes"}
    )
    assert result.proposals == ()
    assert result.withheld[0][1] == "unknown_temporal_scope"


def test_withholds_observations_outside_video_coverage():
    partial = TemporalScope(
        schema_version=2,
        scope_kind="partial",
        timebase="source_presentation_seconds",
        clock_origin="first_valid_video_pts",
        source_duration_seconds=30.0,
        requested=TemporalInterval(0.0, 30.0),
        processed_duration_seconds=10.0,
        streams={"video": TemporalStreamScope(
            coverage_intervals=(TemporalInterval(0.0, 2.0),
                                TemporalInterval(8.0, 16.0)), method="measured", measured=True
        )},
    )
    result = generate_moment_proposals(
        _candidate(), temporal_scope=partial, category_map={"fire": "incidentes"}
    )
    assert result.proposals == ()
    assert result.withheld[0][1] == "outside_video_coverage"


def test_rejects_invalid_category_mapping_values():
    with pytest.raises(ValueError, match="non-empty"):
        generate_moment_proposals(
            _candidate(), temporal_scope=_scope(), category_map={"fire": [" "]}
        )



def test_audio_context_enriches_existing_proposal_and_is_clipped_to_its_interval():
    contextual = [
        {
            "event_type": "audio_peak",
            "source": "audio_peak_detection",
            "timestamp_seconds": 6.0,
            "state": "unknown",
            "confidence": None,
            "contextual_only": True,
            "signal": "audio_peak",
        },
        {
            "event_type": "loudness_burst",
            "source": "loudness_analysis",
            "timestamp_seconds": 7.0,
            "state": "unknown",
            "confidence": None,
            "contextual_only": True,
            "context_start_seconds": 4.0,
            "context_end_seconds": 10.0,
        },
    ]
    result = generate_moment_proposals(
        _candidate(), temporal_scope=_scope(),
        category_map={"fire": "incidentes"},
        contextual_evidence=contextual,
    )

    assert len(result.proposals) == 1
    evidence = result.proposals[0].evidence
    audio_peak = next(item for item in evidence if item["event_type"] == "audio_peak")
    burst = next(item for item in evidence if item["event_type"] == "loudness_burst")
    assert audio_peak["timestamp_seconds"] == 6.0
    assert burst["overlap_start_seconds"] == 5.0
    assert burst["overlap_end_seconds"] == 9.0
    assert burst["timestamp_seconds"] == 7.0


def test_audio_context_alone_does_not_create_moment_proposal():
    result = generate_moment_proposals(
        (), temporal_scope=_scope(), category_map={},
        contextual_evidence=[{
            "event_type": "loudness_burst",
            "source": "loudness_analysis",
            "timestamp_seconds": 7.0,
            "state": "unknown",
            "confidence": None,
            "contextual_only": True,
            "context_start_seconds": 6.0,
            "context_end_seconds": 8.0,
        }],
    )
    assert result.proposals == ()
