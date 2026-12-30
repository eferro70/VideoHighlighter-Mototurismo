"""Timestamped evidence for frames successfully inferred by object detection."""

import pytest

from object_recognition import (
    ObjectCoverageCallbackError,
    _report_object_frame_coverage,
)


def test_object_evidence_covers_only_one_measured_frame_interval():
    evidence = []
    assert _report_object_frame_coverage(
        evidence.append, 25, 1.0, 1.04, time_offset_seconds=30
    )
    assert len(evidence) == 1
    item = evidence[0]
    assert item.stream == "video"
    assert item.producer == "objects"
    assert item.evidence_type == "inferred_frame"
    assert item.evidence_id == "frame-000000025"
    assert item.start_seconds == pytest.approx(31.0)
    assert item.end_seconds == pytest.approx(31.04)


@pytest.mark.parametrize(
    "start,end,offset",
    [
        (None, 1.0, 0.0),
        (1.0, None, 0.0),
        (1.0, 1.0, 0.0),
        (2.0, 1.0, 0.0),
        (-1.0, 1.0, 0.0),
        (1.0, float("nan"), 0.0),
        (1.0, 2.0, float("inf")),
    ],
)
def test_invalid_timestamps_never_create_object_evidence(start, end, offset):
    evidence = []
    assert not _report_object_frame_coverage(
        evidence.append, 10, start, end, offset
    )
    assert evidence == []


def test_no_callback_is_a_noop():
    assert not _report_object_frame_coverage(None, 10, 1.0, 1.1)


def test_object_callback_failure_is_propagated():
    def fail(_evidence):
        raise OSError("sqlite unavailable")

    with pytest.raises(ObjectCoverageCallbackError, match="sqlite unavailable"):
        _report_object_frame_coverage(fail, 10, 1.0, 1.1)
