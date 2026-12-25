from dataclasses import FrozenInstanceError

import pytest

from modules.mototurismo.library.temporal_scope import (
    TemporalInterval,
    TemporalScope,
    TemporalStreamScope,
)


def make_video_stream(**overrides):
    values = {
        "coverage": TemporalInterval(120.0, 600.0),
        "method": "verified_reencode",
        "measured": True,
        "frame_rate_mode": "cfr",
        "boundary_resolution_seconds": 1 / 30,
        "first_pts_seconds": 120.0,
        "last_pts_seconds": 599.966667,
        "sample_rate_hz": None,
        "limitations": (),
    }
    values.update(overrides)
    return TemporalStreamScope(**values)


def make_audio_stream(**overrides):
    values = {
        "coverage": TemporalInterval(120.0, 600.0),
        "method": "verified_audio_trim",
        "measured": True,
        "frame_rate_mode": None,
        "boundary_resolution_seconds": 1 / 48000,
        "first_pts_seconds": 120.0,
        "last_pts_seconds": 599.999979,
        "sample_rate_hz": 48000,
        "limitations": (),
    }
    values.update(overrides)
    return TemporalStreamScope(**values)


def make_partial_scope(**overrides):
    values = {
        "schema_version": 1,
        "scope_kind": "partial",
        "timebase": "source_presentation_seconds",
        "clock_origin": "first_valid_video_pts",
        "source_duration_seconds": 3600.0,
        "requested": TemporalInterval(120.0, 600.0),
        "processed_duration_seconds": 480.0,
        "streams": {
            "video": make_video_stream(),
            "audio": make_audio_stream(),
        },
    }
    values.update(overrides)
    return TemporalScope(**values)


def test_interval_accepts_valid_values():
    interval = TemporalInterval(10.0, 20.0)
    assert interval.start_seconds == 10.0
    assert interval.end_seconds == 20.0
    assert interval.duration_seconds == 10.0


@pytest.mark.parametrize(
    "start,end",
    [
        (10.0, 10.0),
        (20.0, 10.0),
        (float("nan"), 20.0),
        (10.0, float("inf")),
        (True, 20.0),
        (10.0, False),
    ],
)
def test_interval_rejects_invalid_values(start, end):
    with pytest.raises((TypeError, ValueError)):
        TemporalInterval(start, end)


def test_interval_is_immutable():
    interval = TemporalInterval(10.0, 20.0)
    with pytest.raises(FrozenInstanceError):
        interval.start_seconds = 15.0


def test_stream_scope_accepts_video_evidence():
    stream = make_video_stream()
    assert stream.measured is True
    assert stream.frame_rate_mode == "cfr"
    assert stream.sample_rate_hz is None


def test_stream_scope_accepts_audio_evidence():
    stream = make_audio_stream()
    assert stream.sample_rate_hz == 48000


@pytest.mark.parametrize(
    "overrides",
    [
        {"method": ""},
        {"measured": 1},
        {"boundary_resolution_seconds": 0},
        {"boundary_resolution_seconds": float("nan")},
        {"first_pts_seconds": float("inf")},
        {"last_pts_seconds": True},
        {"frame_rate_mode": "variable"},
        {"sample_rate_hz": True},
        {"sample_rate_hz": 0},
        {"limitations": "not-a-sequence"},
    ],
)
def test_stream_scope_rejects_invalid_metadata(overrides):
    with pytest.raises((TypeError, ValueError)):
        make_video_stream(**overrides)


def test_unmeasured_stream_cannot_claim_measured_boundaries():
    with pytest.raises(ValueError):
        make_video_stream(
            measured=False,
            first_pts_seconds=120.0,
            last_pts_seconds=599.9,
        )


def test_stream_scope_rejects_last_pts_before_first_pts():
    with pytest.raises(ValueError):
        make_video_stream(
            first_pts_seconds=200.0,
            last_pts_seconds=100.0,
        )


def test_partial_scope_accepts_independent_audio_and_video_coverage():
    scope = make_partial_scope(
        processed_duration_seconds=470.0,
        streams={
            "video": make_video_stream(coverage=TemporalInterval(0.0, 590.0)),
            "audio": make_audio_stream(
                coverage=TemporalInterval(-0.025, 600.0)
            ),
        }
    )
    assert scope.streams["video"].coverage.end_seconds == 590.0
    assert scope.streams["video"].coverage.start_seconds == 0.0
    assert scope.streams["audio"].coverage.start_seconds == -0.025
    assert scope.processed_duration_seconds == 470.0


def test_processed_duration_uses_common_coverage_clipped_to_request():
    scope = make_partial_scope(
        requested=TemporalInterval(120.0, 600.0),
        processed_duration_seconds=470.0,
        streams={
            "video": make_video_stream(
                coverage=TemporalInterval(100.0, 590.0)
            ),
            "audio": make_audio_stream(
                coverage=TemporalInterval(115.0, 620.0)
            ),
        },
    )

    assert scope.processed_duration_seconds == 470.0

    with pytest.raises(ValueError, match="effective common stream coverage"):
        make_partial_scope(
            processed_duration_seconds=480.0,
            streams={
                "video": make_video_stream(
                    coverage=TemporalInterval(120.0, 590.0)
                ),
                "audio": make_audio_stream(),
            },
        )


def test_scope_rejects_unknown_scope_kind():
    with pytest.raises(ValueError):
        make_partial_scope(scope_kind="unknown")


def test_scope_rejects_requested_interval_beyond_source_duration():
    with pytest.raises(ValueError):
        make_partial_scope(
            requested=TemporalInterval(120.0, 4000.0)
        )


def test_scope_rejects_negative_requested_interval_start():
    with pytest.raises(ValueError, match="requested interval start_seconds"):
        make_partial_scope(requested=TemporalInterval(-0.025, 600.0))


def test_scope_rejects_negative_source_duration():
    with pytest.raises(ValueError, match="source_duration_seconds"):
        make_partial_scope(source_duration_seconds=-1.0)


def test_scope_rejects_inconsistent_processed_duration():
    with pytest.raises(ValueError):
        make_partial_scope(processed_duration_seconds=400.0)


def test_scope_rejects_empty_streams():
    with pytest.raises(ValueError):
        make_partial_scope(streams={})


def test_scope_is_deeply_immutable():
    scope = make_partial_scope()

    with pytest.raises(TypeError):
        scope.streams["audio"] = make_audio_stream()

    with pytest.raises(FrozenInstanceError):
        scope.processed_duration_seconds = 100.0


def test_scope_serialization_round_trip():
    scope = make_partial_scope()

    document = scope.to_dict()
    restored = TemporalScope.from_dict(document)

    assert restored == scope
    assert restored.to_dict() == document


def test_scope_rejects_unsupported_schema_version():
    document = make_partial_scope().to_dict()
    document["schema_version"] = 999

    with pytest.raises(ValueError):
        TemporalScope.from_dict(document)


@pytest.mark.parametrize("version", [1.0, True, "1"])
def test_scope_rejects_non_integer_schema_version(version):
    document = make_partial_scope().to_dict()
    document["schema_version"] = version

    with pytest.raises(ValueError):
        TemporalScope.from_dict(document)


def test_scope_rejects_non_finite_json_numbers():
    document = make_partial_scope().to_dict()
    document["source_duration_seconds"] = float("nan")

    with pytest.raises(ValueError):
        TemporalScope.from_dict(document)


def test_scope_rejects_unknown_document_fields():
    document = make_partial_scope().to_dict()
    document["unrecognized"] = "value"

    with pytest.raises(ValueError):
        TemporalScope.from_dict(document)


def test_scope_rejects_string_limitations_during_deserialization():
    document = make_partial_scope().to_dict()
    document["streams"]["video"]["limitations"] = "timestamp impreciso"

    with pytest.raises(TypeError, match="limitations must be a sequence"):
        TemporalScope.from_dict(document)

def test_full_scope_accepts_complete_audio_and_video_coverage():
    scope = TemporalScope(
        schema_version=1,
        scope_kind="full",
        timebase="source_presentation_seconds",
        clock_origin="first_valid_video_pts",
        source_duration_seconds=3600.0,
        requested=TemporalInterval(0.0, 3600.0),
        processed_duration_seconds=3600.0,
        streams={
            "video": make_video_stream(
                coverage=TemporalInterval(0.0, 3600.0),
                first_pts_seconds=0.0,
                last_pts_seconds=3599.966667,
            ),
            "audio": make_audio_stream(
                coverage=TemporalInterval(0.0, 3600.0),
                first_pts_seconds=0.0,
                last_pts_seconds=3599.999979,
            ),
        },
    )

    assert scope.scope_kind == "full"
    assert scope.processed_duration_seconds == 3600.0
