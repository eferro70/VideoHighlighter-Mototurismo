"""Action evidence is emitted only after a complete inference window."""

import pytest

from modules.vision.action_siglip import (
    ActionCoverageCallbackError,
    _report_action_window_coverage,
)


def test_action_window_evidence_uses_measured_frame_timestamps():
    evidence = []
    timestamps = {10: 1.2, 20: 2.4, 30: 3.6, 40: 4.8}
    assert _report_action_window_coverage(
        evidence.append, 7, [10, 20, 30, 40], timestamps,
        time_offset_seconds=30,
    )
    assert len(evidence) == 1
    item = evidence[0]
    assert item.stream == "video"
    assert item.producer == "actions"
    assert item.evidence_type == "inferred_action_window"
    assert item.evidence_id == "window-000000007"
    assert item.start_seconds == pytest.approx(31.2)
    assert item.end_seconds == pytest.approx(34.8)


@pytest.mark.parametrize(
    "indices,timestamps",
    [
        ([1], {1: 0.1}),
        ([1, 2], {1: 0.1}),
        ([1, 2], {1: 0.1, 2: 0.1}),
        ([1, 2], {1: 0.2, 2: 0.1}),
        ([1, 2], {1: -0.1, 2: 0.1}),
        ([1, 2], {1: 0.1, 2: float("nan")}),
        ([1, 2], {1: 0.1, 2: float("inf")}),
    ],
)
def test_incomplete_or_invalid_window_timestamps_do_not_emit(indices, timestamps):
    evidence = []
    assert not _report_action_window_coverage(
        evidence.append, 0, indices, timestamps
    )
    assert evidence == []


def test_action_window_without_callback_is_noop():
    assert not _report_action_window_coverage(
        None, 0, [1, 2], {1: 0.1, 2: 0.2}
    )


def test_action_coverage_callback_failure_is_not_silenced():
    def fail(_evidence):
        raise OSError("database unavailable")

    with pytest.raises(ActionCoverageCallbackError, match="database unavailable"):
        _report_action_window_coverage(
            fail, 0, [1, 2], {1: 0.1, 2: 0.2}
        )
