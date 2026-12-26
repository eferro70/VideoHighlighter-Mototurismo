"""Presentation-clock metadata and streaming PTS reader tests."""

from __future__ import annotations

from fractions import Fraction
import sys
import types

import pytest

from modules.media.presentation_timeline import PresentationTimeline


class _FakeVideoFrame:
    def __init__(self, pts, time_base=Fraction(1, 10), value=0):
        self.pts = pts
        self.time_base = time_base
        self.value = value

    def to_ndarray(self, *, format):
        assert format == "bgr24"
        return ("bgr24", self.value)


class _FakeAudioFrame:
    def __init__(self, pts, time_base=Fraction(1, 10)):
        self.pts = pts
        self.time_base = time_base


class _FakeStream:
    def __init__(self, index, kind, *, start_time=0, time_base=Fraction(1, 10),
                 rate=Fraction(10, 1)):
        self.index = index
        self.type = kind
        self.start_time = start_time
        self.time_base = time_base
        self.average_rate = rate
        self.base_rate = rate


class _FakeContainer:
    def __init__(self, frames, *, audio=True, video_start=0, audio_start=0):
        self.streams = [_FakeStream(0, "video", start_time=video_start)]
        self.audio_stream = None
        if audio:
            self.audio_stream = _FakeStream(1, "audio", start_time=audio_start)
            self.streams.append(self.audio_stream)
        self.start_time = 0
        self.duration = 1_000_000
        self.format = types.SimpleNamespace(name="fake")
        self._frames = frames
        self.closed = False

    def decode(self, *streams):
        return iter(self._frames)

    def close(self):
        self.closed = True


def _fake_av(container):
    return types.SimpleNamespace(
        open=lambda _path: container,
        VideoFrame=_FakeVideoFrame,
        AudioFrame=_FakeAudioFrame,
        time_base=1_000_000,
    )


def test_cfr_metadata_and_frames_are_streamed_in_decoder_order(monkeypatch):
    container = _FakeContainer([
        _FakeVideoFrame(0, value=0),
        _FakeAudioFrame(0),
        _FakeVideoFrame(1, value=1),
        _FakeVideoFrame(2, value=2),
    ])
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-cfr.mp4")
    assert timeline.metadata["video"]["inspection_complete"] is False
    frames = list(timeline)

    assert [frame.index for frame in frames] == [0, 1, 2]
    assert [frame.pts for frame in frames] == [0, 1, 2]
    assert [frame.source_seconds for frame in frames] == [0.0, 0.1, 0.2]
    assert [frame.container_presentation_seconds for frame in frames] == [
        0.0, 0.1, 0.2,
    ]
    assert [frame.pts_status for frame in frames] == ["valid"] * 3
    assert [frame.frame_bgr[1] for frame in frames] == [0, 1, 2]
    assert timeline.metadata["video"]["frame_rate_mode"] == "cfr"
    assert timeline.metadata["video"]["observed_frame_interval_seconds"] == {
        "count": 2, "minimum": 0.1, "maximum": 0.1, "mean": 0.1,
    }
    assert timeline.metadata["video"]["effective_boundary_precision_seconds"] is None
    assert container.closed


def test_repeating_variable_deltas_are_candidates_not_confirmed_vfr(monkeypatch):
    container = _FakeContainer([
        _FakeVideoFrame(0, time_base=Fraction(1, 1000)),
        _FakeVideoFrame(100, time_base=Fraction(1, 1000)),
        _FakeVideoFrame(300, time_base=Fraction(1, 1000)),
        _FakeVideoFrame(400, time_base=Fraction(1, 1000)),
        _FakeVideoFrame(600, time_base=Fraction(1, 1000)),
        _FakeVideoFrame(700, time_base=Fraction(1, 1000)),
        _FakeVideoFrame(900, time_base=Fraction(1, 1000)),
    ], audio=False)
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-vfr.mkv")
    assert [frame.source_seconds for frame in timeline] == [
        0.0, 0.1, 0.3, 0.4, 0.6, 0.7, 0.9,
    ]
    profile = timeline.metadata["video"]

    assert profile["frame_rate_mode"] == "unknown"
    assert profile["observed_frame_interval_seconds"]["minimum"] == 0.1
    assert profile["observed_frame_interval_seconds"]["maximum"] == 0.2
    assert profile["vfr_pattern_candidates"]
    assert all(
        candidate["status"] == "unconfirmed"
        for candidate in profile["vfr_pattern_candidates"]
    )
    assert profile["effective_boundary_precision_status"] == "not_established"
    assert timeline.metadata["audio"] == {"present": False}


def test_isolated_timestamp_gap_is_unknown_not_vfr(monkeypatch):
    container = _FakeContainer([
        _FakeVideoFrame(0),
        _FakeVideoFrame(1),
        _FakeVideoFrame(2),
        _FakeVideoFrame(7),
        _FakeVideoFrame(8),
        _FakeVideoFrame(9),
    ], audio=False)
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-gap.mkv")
    list(timeline)

    assert timeline.metadata["video"]["frame_rate_mode"] == "unknown"


def test_regressive_pts_does_not_replace_last_valid_time_for_delta(monkeypatch):
    container = _FakeContainer([
        _FakeVideoFrame(0, Fraction(1, 10)),
        _FakeVideoFrame(10, Fraction(1, 10)),
        _FakeVideoFrame(5, Fraction(1, 10)),
        _FakeVideoFrame(15, Fraction(1, 10)),
    ], audio=False)
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-regression.mkv")
    frames = list(timeline)
    interval = timeline.metadata["video"]["observed_frame_interval_seconds"]

    assert [frame.pts_status for frame in frames] == [
        "valid", "valid", "regressive", "valid",
    ]
    assert [frame.pts for frame in frames] == [0, 10, 5, 15]
    assert interval == {
        "count": 1,
        "minimum": 1.0,
        "maximum": 1.0,
        "mean": 1.0,
    }
    assert timeline.metadata["video"]["frame_rate_mode"] == "unknown"


def test_duplicate_pts_break_delta_continuity(monkeypatch):
    container = _FakeContainer([
        _FakeVideoFrame(0),
        _FakeVideoFrame(10),
        _FakeVideoFrame(10),
        _FakeVideoFrame(20),
    ], audio=False)
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-duplicate.mkv")
    frames = list(timeline)
    interval = timeline.metadata["video"]["observed_frame_interval_seconds"]

    assert [frame.pts_status for frame in frames] == [
        "valid", "valid", "duplicate", "valid",
    ]
    assert interval == {
        "count": 1,
        "minimum": 1.0,
        "maximum": 1.0,
        "mean": 1.0,
    }
    assert timeline.metadata["video"]["frame_rate_mode"] == "unknown"


@pytest.mark.parametrize(
    "pts,status",
    [
        (None, "missing_pts"),
        (0, "duplicate"),
        (-1, "regressive"),
        (1, "valid"),
    ],
)
def test_invalid_pts_remain_visible_and_are_never_repaired(monkeypatch, pts, status):
    container = _FakeContainer([
        _FakeVideoFrame(0),
        _FakeVideoFrame(pts),
        _FakeVideoFrame(1),
    ], audio=False)
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-invalid.mkv")
    frames = list(timeline)

    assert frames[1].pts == pts
    assert frames[1].pts_status == status
    if status == "missing_pts":
        assert frames[1].source_seconds is None
    assert timeline.metadata["video"]["frame_rate_mode"] == "unknown"


@pytest.mark.parametrize(
    "frame_time_base,stream_time_base,expected_status",
    [
        (None, None, "missing_timebase"),
        (Fraction(0), Fraction(1, 10), "invalid_timebase"),
    ],
)
def test_missing_or_invalid_timebase_is_explicit_and_has_no_timestamp(
    monkeypatch, frame_time_base, stream_time_base, expected_status,
):
    container = _FakeContainer([_FakeVideoFrame(5, time_base=frame_time_base)],
                               audio=False)
    container.streams[0].time_base = stream_time_base
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-invalid-timebase.mkv")
    frame = next(timeline)

    assert frame.pts == 5
    assert frame.pts_status == expected_status
    assert frame.container_presentation_seconds is None
    assert frame.source_seconds is None


def test_missing_pts_does_not_move_the_visual_anchor(monkeypatch):
    container = _FakeContainer([
        _FakeVideoFrame(0),
        _FakeVideoFrame(None),
        _FakeVideoFrame(2),
        _FakeVideoFrame(3),
    ], audio=False)
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-missing-pts.mkv")
    frames = list(timeline)

    assert timeline.metadata["clock"]["visual_anchor_source_seconds"] == 0.0
    assert [frame.offset_seconds for frame in frames] == [0.0, None, 0.2, 0.3]


def test_audio_source_times_and_offsets_are_distinct(monkeypatch):
    container = _FakeContainer(
        [_FakeAudioFrame(-1), _FakeVideoFrame(10), _FakeVideoFrame(11)],
        video_start=10,
        audio_start=-1,
    )
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-offset.mkv")
    list(timeline)
    audio = timeline.metadata["audio"]

    assert audio["stream_start_container_presentation_seconds"] == -0.1
    assert audio["stream_start_source_seconds"] == -1.1
    assert audio["stream_start_offset_seconds"] == -1.1
    assert audio["first_decoded_frame_container_presentation_seconds"] == -0.1
    assert audio["first_decoded_frame_source_seconds"] == -1.1
    assert audio["first_decoded_frame_offset_seconds"] == -1.1
    assert audio["audible_start_source_seconds"] is None


def test_nonzero_container_and_stream_start_times_are_not_conflated(monkeypatch):
    container = _FakeContainer(
        [_FakeVideoFrame(10), _FakeVideoFrame(11)],
        video_start=8,
        audio=False,
    )
    container.start_time = 700_000
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-nonzero-start.mkv")
    frames = list(timeline)
    metadata = timeline.metadata

    assert metadata["clock"]["visual_anchor_container_presentation_seconds"] == 1.0
    assert frames[0].pts == 10
    assert frames[0].time_base == "1/10"
    assert frames[0].container_presentation_seconds == 1.0
    assert frames[0].source_seconds == 0.0
    assert metadata["format"]["start_time_seconds"] == 0.7
    assert metadata["video"]["stream_start_container_presentation_seconds"] == 0.8
    assert metadata["video"]["stream_start_source_seconds"] == -0.2
    assert metadata["video"]["stream_start_offset_seconds"] == -0.2


def test_video_stream_argument_selects_zero_based_video_ordinal(monkeypatch):
    container = _FakeContainer([_FakeVideoFrame(0)], audio=False)
    second_video = _FakeStream(4, "video", time_base=Fraction(1, 10))
    container.streams.append(second_video)
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-multi-video.mkv", video_stream=1)
    list(timeline)

    assert timeline.metadata["video"]["stream_ordinal"] == 1
    assert timeline.metadata["video"]["stream_index"] == 4


def test_metadata_uses_captured_stream_properties_after_container_close(
    monkeypatch,
):
    container = _FakeContainer([_FakeVideoFrame(0), _FakeVideoFrame(1)],
                               audio=False)
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-closed-metadata.mkv")
    list(timeline)
    container.streams[0].time_base = None
    container.streams[0].start_time = None
    container.streams[0].index = 99

    metadata = timeline.metadata

    assert metadata["video"]["stream_index"] == 0
    assert metadata["video"]["time_base"] == "1/10"
    assert metadata["video"]["stream_start_container_presentation_seconds"] == 0.0


def test_interrupted_iteration_marks_profile_incomplete(monkeypatch):
    container = _FakeContainer([
        _FakeVideoFrame(0),
        _FakeVideoFrame(1),
        _FakeVideoFrame(2),
    ], audio=False)
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    timeline = PresentationTimeline("synthetic-incomplete.mp4")
    next(timeline)
    timeline.close()

    metadata = timeline.metadata
    assert metadata["video"]["inspection_complete"] is False
    assert metadata["video"]["frame_rate_mode"] == "unknown"


def _write_video(path, timestamps):
    av = pytest.importorskip("av")
    np = pytest.importorskip("numpy")

    with av.open(str(path), "w") as output:
        stream = output.add_stream("ffv1", rate=10)
        stream.width, stream.height, stream.pix_fmt = 32, 24, "yuv420p"
        for index, pts in enumerate(timestamps):
            frame = av.VideoFrame.from_ndarray(
                np.full((24, 32, 3), index * 40, dtype=np.uint8),
                format="rgb24",
            )
            frame.pts = pts
            frame.time_base = Fraction(1, 10)
            for packet in stream.encode(frame):
                output.mux(packet)
        for packet in stream.encode():
            output.mux(packet)
    return path


def _write_video_with_offset_audio(path, audio_start_seconds):
    av = pytest.importorskip("av")
    np = pytest.importorskip("numpy")

    with av.open(str(path), "w") as output:
        video = output.add_stream("ffv1", rate=10)
        video.width, video.height, video.pix_fmt = 32, 24, "yuv420p"
        audio = output.add_stream("pcm_s16le", rate=16000)
        audio.layout = "mono"
        for index in range(10):
            frame = av.VideoFrame.from_ndarray(
                np.full((24, 32, 3), index * 20, dtype=np.uint8),
                format="rgb24",
            )
            frame.pts = index
            frame.time_base = Fraction(1, 10)
            for packet in video.encode(frame):
                output.mux(packet)
        for packet in video.encode():
            output.mux(packet)

        samples = np.zeros((1, 1600), dtype=np.int16)
        audio_frame = av.AudioFrame.from_ndarray(
            samples, format="s16", layout="mono")
        audio_frame.sample_rate = 16000
        audio_frame.pts = round(audio_start_seconds * 16000)
        audio_frame.time_base = Fraction(1, 16000)
        for packet in audio.encode(audio_frame):
            output.mux(packet)
        for packet in audio.encode():
            output.mux(packet)
    return path


@pytest.mark.parametrize(
    "filename,timestamps,expected_mode,expected_times",
    [
        ("cfr.mkv", [0, 1, 2, 3, 4], "cfr", [0, .1, .2, .3, .4]),
        ("vfr-candidate.mkv", [0, 1, 3, 4, 7], "unknown", [0, .1, .3, .4, .7]),
    ],
)
def test_real_fixture_pts_and_rate_mode(
    tmp_path, filename, timestamps, expected_mode, expected_times
):
    path = _write_video(tmp_path / filename, timestamps)
    with PresentationTimeline(str(path)) as timeline:
        frames = list(timeline)
        metadata = timeline.metadata

    assert [frame.source_seconds for frame in frames] == pytest.approx(
        expected_times, abs=0.002)
    assert [frame.pts_status for frame in frames] == ["valid"] * len(expected_times)
    assert metadata["video"]["frame_rate_mode"] == expected_mode
    assert metadata["video"]["frame_count_observed"] == len(expected_times)
    assert metadata["audio"] == {"present": False}


def test_real_audio_offset_is_reported_in_source_clock_and_from_video_anchor(
    tmp_path,
):
    path = _write_video_with_offset_audio(
        tmp_path / "audio-offset.mkv", audio_start_seconds=0.2)
    with PresentationTimeline(str(path)) as timeline:
        frames = list(timeline)
        metadata = timeline.metadata

    assert len(frames) == 10
    audio = metadata["audio"]
    assert audio["present"] is True
    assert audio["stream_start_source_seconds"] == pytest.approx(0.2, abs=0.002)
    assert audio["stream_start_offset_seconds"] == pytest.approx(0.2, abs=0.002)
    assert audio["first_decoded_frame_source_seconds"] == pytest.approx(
        0.2, abs=0.002)
    assert audio["first_decoded_frame_offset_seconds"] == pytest.approx(
        0.2, abs=0.002)


def test_pyav_probe_fallback_includes_stream_time_metadata(tmp_path):
    pytest.importorskip("av")
    path = _write_video(tmp_path / "probe-time.mkv", [0, 1, 2])

    info = ffmpeg_tools_probe_without_ffprobe(path)

    video = next(stream for stream in info["streams"]
                 if stream["codec_type"] == "video")
    assert video["start_pts"] is not None
    assert video["time_base"]
    assert video["start_time"] is not None
    if "duration_ts" in video:
        assert video["duration_ts"] > 0
    assert info["format"]["start_time"] is not None
    assert float(info["format"]["duration"]) > 0


def ffmpeg_tools_probe_without_ffprobe(path):
    from modules.media import ffmpeg_tools

    return ffmpeg_tools._probe_with_pyav(str(path))


@pytest.mark.parametrize("video_stream", [-1, True, 1.5, "0"])
def test_video_stream_rejects_invalid_ordinals(monkeypatch, video_stream):
    container = _FakeContainer([_FakeVideoFrame(0)], audio=False)
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    expected = ValueError if video_stream == -1 else TypeError
    with pytest.raises(expected):
        PresentationTimeline("synthetic-invalid-ordinal.mkv",
                             video_stream=video_stream)

    assert not container.closed


def test_initialization_closes_container_when_stream_metadata_fails(monkeypatch):
    container = _FakeContainer([_FakeVideoFrame(0)], audio=False)
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    def fail_capture(_self, _stream):
        raise RuntimeError("synthetic metadata failure")

    monkeypatch.setattr(
        PresentationTimeline, "_capture_stream_metadata", fail_capture
    )

    with pytest.raises(RuntimeError, match="synthetic metadata failure"):
        PresentationTimeline("synthetic-init-metadata-error.mkv")

    assert container.closed


def test_initialization_closes_container_when_decoder_creation_fails(monkeypatch):
    container = _FakeContainer([_FakeVideoFrame(0)], audio=False)

    def fail_decode(*_streams):
        raise RuntimeError("synthetic decoder failure")

    container.decode = fail_decode
    monkeypatch.setitem(sys.modules, "av", _fake_av(container))

    with pytest.raises(RuntimeError, match="synthetic decoder failure"):
        PresentationTimeline("synthetic-init-decoder-error.mkv")

    assert container.closed
