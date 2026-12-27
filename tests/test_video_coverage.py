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


def test_pts_discontinuity_is_preserved_as_a_coverage_gap(monkeypatch):
    frames = [
        _Frame(0), _Frame(1), _Frame(2),
        _Frame(5), _Frame(6), _Frame(7),
    ]
    container = _Container(frames)
    _install_av(monkeypatch, container)
    evidence = []

    summary = decode_video_coverage(
        "ride.mp4",
        on_chunk_completed=evidence.append,
        chunk_seconds=0.5,
    )

    assert summary.frame_count == 6
    intervals = [(item.start_seconds, item.end_seconds) for item in evidence]
    assert len(intervals) == 2
    assert intervals[0] == pytest.approx((0.0, 0.3))
    assert intervals[1] == pytest.approx((0.5, 0.8))


def test_last_frame_without_duration_is_not_extended_to_guessed_eof(monkeypatch):
    container = _Container([
        _Frame(0), _Frame(1), _Frame(2, duration=None),
    ])
    _install_av(monkeypatch, container)
    evidence = []

    summary = decode_video_coverage(
        "ride.mp4",
        on_chunk_completed=evidence.append,
        chunk_seconds=1,
    )

    assert summary.frame_count == 3
    assert summary.duration_seconds == pytest.approx(0.2)
    assert [(item.start_seconds, item.end_seconds) for item in evidence] == [
        (0.0, 0.2)
    ]


def test_non_monotonic_pts_fails_without_claiming_unfinished_interval(monkeypatch):
    container = _Container([
        _Frame(0), _Frame(1), _Frame(2), _Frame(1),
    ])
    _install_av(monkeypatch, container)
    evidence = []

    with pytest.raises(VideoCoverageDecodeError, match="not strictly increasing"):
        decode_video_coverage(
            "ride.mp4",
            on_chunk_completed=evidence.append,
            chunk_seconds=0.2,
        )

    assert [(item.start_seconds, item.end_seconds) for item in evidence] == [
        (0.0, 0.2)
    ]


def test_real_pyav_encoded_video_produces_pts_coverage(tmp_path):
    av = pytest.importorskip("av")
    np = pytest.importorskip("numpy")
    path = str(tmp_path / "synthetic.mkv")

    output = av.open(path, mode="w")
    stream = output.add_stream("mpeg4", rate=10)
    stream.width = 64
    stream.height = 48
    stream.pix_fmt = "yuv420p"
    for index in range(12):
        pixels = np.full((48, 64, 3), index * 10, dtype=np.uint8)
        frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
        for packet in stream.encode(frame):
            output.mux(packet)
    for packet in stream.encode():
        output.mux(packet)
    output.close()

    evidence = []
    summary = decode_video_coverage(
        path,
        on_chunk_completed=evidence.append,
        chunk_seconds=0.4,
    )

    assert summary.frame_count == 12
    assert summary.evidence_count == len(evidence)
    assert summary.duration_seconds == pytest.approx(1.2, abs=0.11)
    assert evidence
    assert evidence[0].start_seconds == pytest.approx(0.0, abs=0.01)
    assert evidence[-1].end_seconds == pytest.approx(1.2, abs=0.11)
    assert all(
        left.end_seconds <= right.start_seconds + 1e-9
        for left, right in zip(evidence, evidence[1:])
    )
