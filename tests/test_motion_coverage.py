"""Motion evidence is limited to successfully analysed, timestamped frame pairs."""

import pytest

from modules.segments.motion_scene_detect_optimized import (
    MotionCoverageCallbackError,
    _report_motion_pair_coverage,
)


def test_motion_evidence_uses_measured_pair_times_and_range_offset():
    evidence = []
    timestamps = {10: 2.0, 15: 2.17}

    emitted = _report_motion_pair_coverage(
        evidence.append,
        timestamps,
        current_frame_idx=15,
        frame_skip=5,
        time_offset_seconds=30,
    )

    assert emitted is True
    assert len(evidence) == 1
    item = evidence[0]
    assert item.stream == "video"
    assert item.producer == "motion"
    assert item.evidence_type == "processed_frame_pair"
    assert item.evidence_id == "frames-000000010-000000015"
    assert item.start_seconds == pytest.approx(32.0)
    assert item.end_seconds == pytest.approx(32.17)


@pytest.mark.parametrize(
    "timestamps",
    [
        {},
        {10: 2.0},
        {10: 2.0, 15: 2.0},
        {10: 2.2, 15: 2.0},
        {10: -0.1, 15: 0.2},
        {10: float("nan"), 15: 0.2},
        {10: 0.1, 15: float("inf")},
    ],
)
def test_missing_or_invalid_timestamps_never_create_evidence(timestamps):
    evidence = []
    emitted = _report_motion_pair_coverage(
        evidence.append,
        timestamps,
        current_frame_idx=15,
        frame_skip=5,
    )
    assert emitted is False
    assert evidence == []


def test_missing_callback_is_a_noop():
    assert _report_motion_pair_coverage(
        None, {10: 1.0, 15: 1.2}, 15, 5
    ) is False


def test_callback_failure_is_not_silenced():
    def fail(_evidence):
        raise OSError("storage unavailable")

    with pytest.raises(MotionCoverageCallbackError, match="storage unavailable"):
        _report_motion_pair_coverage(
            fail,
            {10: 1.0, 15: 1.2},
            current_frame_idx=15,
            frame_skip=5,
        )
