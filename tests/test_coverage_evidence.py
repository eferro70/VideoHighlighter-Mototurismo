from dataclasses import FrozenInstanceError

import pytest

from modules.media.coverage_evidence import (
    CoverageEvidence,
    CoverageEvidenceCollector,
    CoverageResult,
)
from modules.mototurismo.library.temporal_scope import TemporalInterval


def make_evidence(
    start=0,
    end=10,
    stream="video",
    producer="detector",
    evidence_type="frames",
    evidence_id=None,
):
    return CoverageEvidence(
        stream=stream,
        start_seconds=start,
        end_seconds=end,
        producer=producer,
        evidence_type=evidence_type,
        evidence_id=evidence_id,
    )


def test_evidence_accepts_valid_values():
    item = make_evidence(evidence_id="run-1")

    assert item.stream == "video"
    assert item.start_seconds == 0.0
    assert item.end_seconds == 10.0
    assert item.evidence_id == "run-1"
    assert item.interval.duration_seconds == 10.0


def test_evidence_is_immutable():
    item = make_evidence()

    with pytest.raises(FrozenInstanceError):
        item.start_seconds = 5


@pytest.mark.parametrize("stream", ["", "image", "VIDEO", None, []])
def test_evidence_rejects_invalid_stream(stream):
    with pytest.raises((TypeError, ValueError)):
        make_evidence(stream=stream)


@pytest.mark.parametrize(
    "start,end",
    [
        (10, 10),
        (20, 10),
        (float("nan"), 20),
        (10, float("inf")),
        (True, 20),
        (10, False),
    ],
)
def test_evidence_rejects_invalid_intervals(start, end):
    with pytest.raises((TypeError, ValueError)):
        make_evidence(start=start, end=end)


@pytest.mark.parametrize(
    "field,value",
    [
        ("producer", ""),
        ("producer", "  "),
        ("evidence_type", ""),
        ("evidence_type", "  "),
        ("evidence_id", ""),
    ],
)
def test_evidence_rejects_empty_text(field, value):
    with pytest.raises(ValueError):
        make_evidence(**{field: value})


def test_evidence_serialization_round_trip():
    item = make_evidence(evidence_id="run-42")

    restored = CoverageEvidence.from_dict(item.to_dict())

    assert restored == item


def test_collector_preserves_duplicate_evidence():
    collector = CoverageEvidenceCollector()
    item = make_evidence()

    collector.add(item)
    collector.add(item)

    assert collector.evidence == (item, item)
    assert len(collector.evidence) == 2


def test_collector_rejects_non_evidence():
    collector = CoverageEvidenceCollector()

    with pytest.raises(TypeError):
        collector.add({"stream": "video"})


def test_collector_does_not_expose_mutable_history():
    collector = CoverageEvidenceCollector()
    collector.add(make_evidence())

    history = collector.evidence

    assert isinstance(history, tuple)
    assert len(history) == 1


def test_overlapping_and_duplicate_evidence_is_consolidated():
    collector = CoverageEvidenceCollector()

    collector.add(make_evidence(0, 10))
    collector.add(make_evidence(5, 15))
    collector.add(make_evidence(0, 10))

    result = collector.build()

    key = ("video", "detector", "frames")

    assert len(result.evidence) == 3
    assert result.coverage_by_source[key] == (
        TemporalInterval(0, 15),
    )


def test_adjacent_intervals_are_not_merged():
    collector = CoverageEvidenceCollector()

    collector.add(make_evidence(start=0, end=10))
    collector.add(make_evidence(start=10, end=20))

    result = collector.build()

    key = ("video", "detector", "frames")

    assert result.coverage_by_source[key] == (
        TemporalInterval(0, 10),
        TemporalInterval(10, 20),
    )


def test_sources_are_grouped_independently():
    collector = CoverageEvidenceCollector()

    collector.add(make_evidence(0, 10, producer="detector_a"))
    collector.add(make_evidence(2, 8, producer="detector_b"))
    collector.add(
        make_evidence(
            stream="audio",
            start=0,
            end=5,
            producer="transcriber",
            evidence_type="chunks",
        )
    )

    result = collector.build()

    assert set(result.coverage_by_source) == {
        ("video", "detector_a", "frames"),
        ("video", "detector_b", "frames"),
        ("audio", "transcriber", "chunks"),
    }


def test_requested_interval_clips_coverage_and_calculates_gaps():
    collector = CoverageEvidenceCollector()

    collector.add(make_evidence(start=-5, end=5))
    collector.add(make_evidence(start=10, end=15))
    collector.add(make_evidence(start=18, end=25))

    result = collector.build(TemporalInterval(0, 20))

    key = ("video", "detector", "frames")

    assert result.coverage_by_source[key] == (
        TemporalInterval(0, 5),
        TemporalInterval(10, 15),
        TemporalInterval(18, 20),
    )

    assert result.gaps_by_source[key] == (
        TemporalInterval(5, 10),
        TemporalInterval(15, 18),
    )


def test_no_requested_interval_means_no_gap_calculation():
    collector = CoverageEvidenceCollector()
    collector.add(make_evidence())

    result = collector.build()

    key = ("video", "detector", "frames")

    assert result.requested is None
    assert result.coverage_by_source[key] == (
        TemporalInterval(0, 10),
    )
    assert result.gaps_by_source == {}


def test_empty_collector_returns_empty_result():
    result = CoverageEvidenceCollector().build(
        TemporalInterval(0, 20)
    )

    assert result.evidence == ()
    assert result.coverage_by_source == {}
    assert result.gaps_by_source == {}


def test_result_serialization_preserves_history_and_coverage():
    collector = CoverageEvidenceCollector()
    collector.add(make_evidence(0, 10, evidence_id="first"))
    collector.add(make_evidence(5, 15, evidence_id="second"))

    result = collector.build(TemporalInterval(0, 20))
    data = result.to_dict()

    assert len(data["evidence"]) == 2
    assert data["requested"] == {
        "start_seconds": 0.0,
        "end_seconds": 20.0,
    }
    assert len(data["sources"]) == 1


def test_result_serialization_round_trip():
    collector = CoverageEvidenceCollector()
    collector.add(make_evidence(0, 5, evidence_id="first"))
    collector.add(make_evidence(10, 15, evidence_id="second"))

    original = collector.build(TemporalInterval(0, 20))
    restored = CoverageResult.from_dict(original.to_dict())

    assert restored == original
    assert restored.to_dict() == original.to_dict()


def test_result_preserves_source_with_empty_clipped_coverage():
    collector = CoverageEvidenceCollector()
    collector.add(make_evidence(30, 40))

    result = collector.build(TemporalInterval(0, 20))
    key = ("video", "detector", "frames")

    assert result.coverage_by_source[key] == ()
    assert result.gaps_by_source[key] == (TemporalInterval(0, 20),)

    restored = CoverageResult.from_dict(result.to_dict())
    assert restored == result


def test_result_maps_are_immutable():
    collector = CoverageEvidenceCollector()
    collector.add(make_evidence())

    result = collector.build()

    with pytest.raises(TypeError):
        result.coverage_by_source[("video", "other", "frames")] = ()


def test_result_rejects_mutable_interval_collections():
    evidence = (make_evidence(),)

    with pytest.raises(TypeError):
        CoverageResult(
            evidence=evidence,
            coverage_by_source={
                ("video", "detector", "frames"): [
                    TemporalInterval(0, 10)
                ]
            },
            gaps_by_source={},
        )


def test_result_rejects_missing_coverage_source():
    with pytest.raises(ValueError):
        CoverageResult(
            evidence=(make_evidence(),),
            coverage_by_source={},
            gaps_by_source={},
        )


def test_result_rejects_gaps_without_requested_interval():
    with pytest.raises(ValueError):
        CoverageResult(
            evidence=(make_evidence(),),
            coverage_by_source={
                ("video", "detector", "frames"): (
                    TemporalInterval(0, 10),
                )
            },
            gaps_by_source={
                ("video", "detector", "frames"): (
                    TemporalInterval(10, 20),
                )
            },
        )


def test_result_from_dict_rejects_duplicate_sources():
    collector = CoverageEvidenceCollector()
    collector.add(make_evidence())

    data = collector.build().to_dict()
    data["sources"].append(data["sources"][0])

    with pytest.raises(ValueError, match="duplicate source"):
        CoverageResult.from_dict(data)


def test_result_from_dict_rejects_unexpected_fields():
    data = CoverageEvidenceCollector().build().to_dict()
    data["unexpected"] = True

    with pytest.raises(ValueError, match="result fields mismatch"):
        CoverageResult.from_dict(data)


def test_result_rejects_coverage_not_supported_by_history():
    with pytest.raises(ValueError, match="do not match evidence history"):
        CoverageResult(
            evidence=(make_evidence(0, 10),),
            coverage_by_source={
                ("video", "detector", "frames"): (
                    TemporalInterval(0, 5),
                )
            },
            gaps_by_source={},
        )


def test_result_rejects_incomplete_gap_complement():
    with pytest.raises(ValueError, match="exact complement"):
        CoverageResult(
            evidence=(make_evidence(0, 5),),
            coverage_by_source={
                ("video", "detector", "frames"): (
                    TemporalInterval(0, 5),
                )
            },
            gaps_by_source={
                ("video", "detector", "frames"): (
                    TemporalInterval(10, 20),
                )
            },
            requested=TemporalInterval(0, 20),
        )

def test_evidence_rejects_integer_too_large_for_float():
    with pytest.raises((ValueError, OverflowError)):
        make_evidence(start=10**10000, end=10**10001)