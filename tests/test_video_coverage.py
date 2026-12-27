"""Tests for PTS-based video coverage evidence."""

from fractions import Fraction
from types import SimpleNamespace

import pytest

from modules.media.video_coverage import (
    VideoCoverageDecodeError,
    decode_video_coverage,
)


class _Frame:
    def __init__(self, pts, *, duration=1, time_base=Fraction(1, 10)):
        self.pts = pts
        self.duration = duration
        self.time_base = time_base


class _Container:
    def __init__(self, frames, *, fail_after=None):
        self.stream = SimpleNamespace(time_base=Fraction(1, 10))
        self.streams = SimpleNamespace(video=[self.stream])
        self.frames = frames
        self.fail_after = fail_after
        self.closed = False

    def decode(self, _stream):
        for index, frame in enumerate(self.frames):
            if self.fail_after is not None and index == self.fail_after:
                raise RuntimeError("corrupt packet")
            yield frame

    def close(self):
        self.closed = True


def _install_av(monkeypatch, container):
    import sys
    monkeypatch.setitem(
        sys.modules,
        "av",
        SimpleNamespace(open=lambda *_args, **_kwargs: container),
    )


def test_emits_pts_based_chunks_after_successful_decode(monkeypatch):
    container = _Container([_Frame(100 + i) for i in range(25)])
    _install_av(monkeypatch, container)
    evidence = []

    summary = decode_video_coverage(
        "ride.mp4",
        on_chunk_completed=evidence.append,
        chunk_seconds=1,
    )

    assert summary.frame_count == 25
    assert summary.evidence_count == 3
    assert summary.first_pts_seconds == pytest.approx(10.0)
    assert summary.last_pts_seconds == pytest.approx(12.4)
    assert summary.duration_seconds == pytest.approx(2.5)
    intervals = [
        (item.start_seconds, item.end_seconds) for item in evidence
    ]
    expected = [(0.0, 1.0), (1.0, 2.0), (2.0, 2.5)]
    assert len(intervals) == len(expected)
    for actual, wanted in zip(intervals, expected):
        assert actual == pytest.approx(wanted)
    assert all(item.stream == "video" for item in evidence)
    assert container.closed


def test_decode_error_keeps_only_previously_completed_chunks(monkeypatch):
    container = _Container(
        [_Frame(100 + i) for i in range(25)],
        fail_after=15,
    )
    _install_av(monkeypatch, container)
    evidence = []

    with pytest.raises(VideoCoverageDecodeError, match="corrupt packet"):
        decode_video_coverage(
            "ride.mp4",
            on_chunk_completed=evidence.append,
            chunk_seconds=1,
        )

    assert [(item.start_seconds, item.end_seconds) for item in evidence] == [
        (0.0, 1.0)
    ]
    assert container.closed


def test_cancelled_decode_does_not_emit_unfinished_chunk(monkeypatch):
    class CancelAfterFirstChunk:
        cancelled = False

        def is_set(self):
            return self.cancelled

    flag = CancelAfterFirstChunk()
    container = _Container([_Frame(100 + i) for i in range(25)])
    _install_av(monkeypatch, container)
    evidence = []

    def on_evidence(item):
        evidence.append(item)
        flag.cancelled = True

    summary = decode_video_coverage(
        "ride.mp4",
        on_chunk_completed=on_evidence,
        cancel_flag=flag,
        chunk_seconds=1,
    )

    assert summary.cancelled is True
    assert [(item.start_seconds, item.end_seconds) for item in evidence] == [
        (0.0, 1.0)
    ]


def test_rejects_missing_pts_without_claiming_coverage(monkeypatch):
    container = _Container([_Frame(100), SimpleNamespace(pts=None, duration=1)])
    _install_av(monkeypatch, container)
    evidence = []

    with pytest.raises(VideoCoverageDecodeError, match="no integer presentation timestamp"):
        decode_video_coverage(
            "ride.mp4",
            on_chunk_completed=evidence.append,
            chunk_seconds=1,
        )

    assert evidence == []


def test_callback_errors_are_not_misreported_as_decode_errors(monkeypatch):
    container = _Container([_Frame(100 + i) for i in range(12)])
    _install_av(monkeypatch, container)

    def fail(_evidence):
        raise OSError("database unavailable")

    with pytest.raises(OSError, match="database unavailable"):
        decode_video_coverage(
            "ride.mp4",
            on_chunk_completed=fail,
            chunk_seconds=1,
        )


@pytest.mark.parametrize("chunk_seconds", [0, -1, float("inf"), float("nan")])
def test_rejects_invalid_chunk_size(monkeypatch, chunk_seconds):
    with pytest.raises(ValueError, match="chunk_seconds"):
        decode_video_coverage("ride.mp4", chunk_seconds=chunk_seconds)
