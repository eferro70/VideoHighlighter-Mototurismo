from copy import deepcopy
import json
from pathlib import Path

import pytest

from modules.mototurismo.analysis.snapshot_service import (
    persist_cached_analysis,
)
from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.repositories.analysis_snapshots import (
    AnalysisSnapshotRepository,
)
from modules.mototurismo.library.repositories.video_assets import (
    VideoAssetRepository,
)


@pytest.fixture
def connection(tmp_path):
    db = connect_database(tmp_path / "library.sqlite3")
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def video_file(tmp_path):
    path = tmp_path / "viagem.mp4"
    path.write_bytes(b"video-original-content")
    return path


@pytest.fixture
def cache_data():
    return {
        "cache_complete": True,
        "video_path": "/videos/viagem.mp4",
        "video_hash": "legacy-path-hash",
        "cached_at": "2026-12-24T10:00:00Z",
        "cache_version": "1.1",
        "analysis_signature": "abc123",
        "analysis_parameters": {"sample_rate": 5},
        "pipeline_version": "1.0",
        "video_metadata": {"duration": 120.0, "fps": 30.0},
        "transcript": {
            "segments": [],
            "language": "pt",
            "cached_full_transcript": True,
        },
        "objects": [],
        "actions": [],
        "actions_all": [],
        "scenes": [],
        "motion_events": [],
        "motion_peaks": [],
        "audio": {"peaks": [], "waveform": None},
    }


class FakeCache:
    def __init__(self, data):
        self.data = deepcopy(data)
        self.calls = []

    def load(self, video_path, params=None):
        self.calls.append((video_path, params))
        return deepcopy(self.data)


def persist(connection, cache, video_file, tmp_path, **kwargs):
    return persist_cached_analysis(
        connection,
        cache,
        video_file,
        payload_dir=tmp_path / "snapshots",
        **kwargs,
    )


def test_creates_asset_and_activates_snapshot(
    connection, cache_data, video_file, tmp_path
):
    cache = FakeCache(cache_data)

    result = persist(connection, cache, video_file, tmp_path)

    asset = VideoAssetRepository(connection).get(result.video_id)
    active = AnalysisSnapshotRepository(connection).active_for_video(
        result.video_id
    )

    assert asset is not None
    assert asset.original_path == str(video_file)
    assert asset.content_fingerprint == result.source_fingerprint
    assert asset.active_snapshot_id == result.snapshot_id
    assert active is not None
    assert active.status == "completed"
    assert active.validation_state == "validated"
    assert Path(result.payload_path).is_file()
    assert result.reused_video_asset is False
    assert len(cache.calls) == 1


def test_reuses_existing_video_asset(
    connection, cache_data, video_file, tmp_path
):
    cache = FakeCache(cache_data)

    first = persist(connection, cache, video_file, tmp_path)
    second = persist(connection, cache, video_file, tmp_path)

    assets = VideoAssetRepository(connection)
    snapshots = AnalysisSnapshotRepository(connection)

    assert first.video_id == second.video_id
    assert second.reused_video_asset is True
    assert second.previous_fingerprint == first.source_fingerprint
    assert len(assets.list_for_trip(None)) == 0
    assert len(snapshots.list_for_video(first.video_id)) == 2
    assert snapshots.active_for_video(first.video_id).id == second.snapshot_id


def test_changed_video_invalidates_old_snapshot(
    connection, cache_data, video_file, tmp_path
):
    cache = FakeCache(cache_data)

    first = persist(connection, cache, video_file, tmp_path)

    video_file.write_bytes(b"video-modified-content")

    second = persist(connection, cache, video_file, tmp_path)

    asset = VideoAssetRepository(connection).get(first.video_id)
    snapshots = AnalysisSnapshotRepository(connection)

    assert second.video_id == first.video_id
    assert second.reused_video_asset is True
    assert second.previous_fingerprint == first.source_fingerprint
    assert second.source_fingerprint != first.source_fingerprint
    assert asset.content_fingerprint == second.source_fingerprint
    assert asset.active_snapshot_id == second.snapshot_id
    assert snapshots.active_for_video(first.video_id).id == second.snapshot_id


def test_missing_cache_does_not_create_new_asset(
    connection, video_file, tmp_path
):
    cache = FakeCache(None)

    with pytest.raises(ValueError, match="No compatible analysis cache"):
        persist(connection, cache, video_file, tmp_path)

    count = connection.execute(
        "SELECT COUNT(*) FROM video_assets"
    ).fetchone()[0]

    assert count == 0


def test_changed_existing_video_is_invalidated_even_without_new_cache(
    connection, cache_data, video_file, tmp_path
):
    cache = FakeCache(cache_data)
    first = persist(connection, cache, video_file, tmp_path)

    video_file.write_bytes(b"new-content")
    missing_cache = FakeCache(None)

    with pytest.raises(ValueError, match="No compatible analysis cache"):
        persist(connection, missing_cache, video_file, tmp_path)

    asset = VideoAssetRepository(connection).get(first.video_id)
    snapshots = AnalysisSnapshotRepository(connection)

    assert asset.content_fingerprint != first.source_fingerprint
    assert asset.active_snapshot_id is None
    assert snapshots.active_for_video(first.video_id) is None


def test_rejects_partial_coverage_by_default(
    connection, cache_data, video_file, tmp_path
):
    cache_data["transcript"]["cached_full_transcript"] = False
    cache = FakeCache(cache_data)

    with pytest.raises(ValueError, match="Partial analysis coverage"):
        persist(connection, cache, video_file, tmp_path)

    asset_count = connection.execute(
        "SELECT COUNT(*) FROM video_assets"
    ).fetchone()[0]
    snapshot_count = connection.execute(
        "SELECT COUNT(*) FROM analysis_snapshots"
    ).fetchone()[0]

    assert asset_count == 1
    assert snapshot_count == 0


def test_required_coverage_failure_marks_snapshot_failed(
    connection, cache_data, video_file, tmp_path
):
    del cache_data["objects"]
    cache = FakeCache(cache_data)

    with pytest.raises(Exception, match="complete required coverage"):
        persist(
            connection,
            cache,
            video_file,
            tmp_path,
            required_coverage=("objects",),
        )

    asset = connection.execute(
        "SELECT id, active_snapshot_id FROM video_assets"
    ).fetchone()

    snapshots = AnalysisSnapshotRepository(connection)
    created = snapshots.list_for_video(asset["id"])

    assert len(created) == 1
    assert created[0].status == "failed"
    assert created[0].validation_state == "failed"
    assert asset["active_snapshot_id"] is None



def test_snapshot_payload_preserves_event_observation_history_and_gaps(
    connection, cache_data, video_file, tmp_path
):
    from modules.media.event_timeline import (
        EventObservation,
        group_event_observations,
    )

    observations = (
        EventObservation("fire", 0.0, "present", "object_detector", 0.98),
        EventObservation("fire", 0.5, "occluded", "human"),
        EventObservation("fire", 1.0, "present", "object_detector", 0.91),
        EventObservation("fire", 1.5, "unknown", "human"),
        EventObservation("fire", 2.0, "present", "object_detector", 0.87),
    )
    candidates = group_event_observations(
        observations, max_gap_seconds=2.0
    )
    event_timeline = {
        "schema": "mototurismo-event-timeline/1",
        "max_gap_seconds": 2.0,
        "observations": [item.to_dict() for item in observations],
        "candidates": [item.to_dict() for item in candidates],
    }
    cache_data["event_timeline"] = event_timeline

    result = persist(
        connection, FakeCache(cache_data), video_file, tmp_path
    )

    with Path(result.payload_path).open(encoding="utf-8") as source:
        envelope = json.load(source)

    restored_timeline = envelope["payload"]["event_timeline"]
    assert restored_timeline == event_timeline
    assert len(restored_timeline["observations"]) == 5
    assert [
        gap["kind"]
        for gap in restored_timeline["candidates"][0]["gaps"]
    ] == ["occluded", "unknown"]

    active = AnalysisSnapshotRepository(connection).active_for_video(
        result.video_id
    )
    assert active is not None
    assert active.id == result.snapshot_id
    assert active.status == "completed"
