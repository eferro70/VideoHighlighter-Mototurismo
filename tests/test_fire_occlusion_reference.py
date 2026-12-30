"""Human-reviewed reference annotations for the dashcam fire/occlusion case.

This is annotation data, not detector output. Frame numbers are 1-based and
timestamps identify sampled frames; they do not imply continuous visibility
between samples. The source video is intentionally not included in the repo.
"""

from math import isclose


SOURCE_VIDEO = "FILE261216-071328-000306.MP4"

REFERENCE = {
    "source_video": SOURCE_VIDEO,
    "event": "fire",
    "annotation_origin": "human_review",
    "sampling_runs": {
        "coarse": {
            "fps": 2,
            "observations": {
                1: "fire_visible",
                2: "fire_visible",
                3: "fire_visible",
                4: "fire_visible",
                5: "occluded_by_passing_vehicle",
                6: "occluded_by_passing_vehicle",
                7: "smoke_and_fire_visible",
                8: "no_fire_or_smoke_visible",
            },
        },
        "detailed": {
            "fps": 5,
            "observations": {
                **{frame: "fire_visible" for frame in range(1, 9)},
                17: "fire_visible",
                18: "fire_visible",
                19: "fire_trace",
                **{frame: "no_fire_or_smoke_visible" for frame in range(20, 26)},
            },
        },
    },
    # Frames 9-16 in the detailed sampling run were not individually
    # classified. Do not turn this unannotated gap into a negative or a
    # continuous-fire claim. The coarse run independently confirms visual
    # occlusion at 2.0-2.5 s and smoke/fire visible again at 3.0 s.
    "detailed_unannotated_frames": list(range(9, 17)),
}


def _timestamp(frame_number, fps):
    """Timestamp of a 1-based sampled frame, not an interval boundary."""
    return (frame_number - 1) / fps


def test_detailed_reference_keeps_both_visible_fire_windows_separate():
    run = REFERENCE["sampling_runs"]["detailed"]
    fps = run["fps"]
    observations = run["observations"]

    first_window = [
        _timestamp(frame, fps)
        for frame, label in observations.items()
        if label == "fire_visible" and frame <= 8
    ]
    second_window = [
        _timestamp(frame, fps)
        for frame, label in observations.items()
        if label == "fire_visible" and frame >= 17
    ]

    assert first_window == [i / 5 for i in range(8)]
    assert second_window == [3.2, 3.4]
    assert isclose(_timestamp(19, fps), 3.6)
    assert observations[19] == "fire_trace"
    assert all(
        observations[frame] == "no_fire_or_smoke_visible"
        for frame in range(20, 26)
    )


def test_coarse_reference_records_occlusion_as_occlusion_not_fire_absence():
    run = REFERENCE["sampling_runs"]["coarse"]
    observations = run["observations"]

    assert observations[5] == "occluded_by_passing_vehicle"
    assert observations[6] == "occluded_by_passing_vehicle"
    assert isclose(_timestamp(5, run["fps"]), 2.0)
    assert isclose(_timestamp(6, run["fps"]), 2.5)
    assert observations[7] == "smoke_and_fire_visible"
    assert observations[8] == "no_fire_or_smoke_visible"


def test_unannotated_detailed_gap_is_not_interpolated_as_continuous_fire():
    run = REFERENCE["sampling_runs"]["detailed"]
    observations = run["observations"]

    assert REFERENCE["detailed_unannotated_frames"] == list(range(9, 17))
    assert all(frame not in observations for frame in range(9, 17))
    assert not any(
        label in {"fire_visible", "fire_trace"}
        for label in (observations.get(frame) for frame in range(9, 17))
    )
