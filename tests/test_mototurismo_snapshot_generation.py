import hashlib
import json

import pytest

from modules.media.event_timeline import EventObservation, group_event_observations
from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.repositories.analysis_snapshots import AnalysisSnapshotRepository
from modules.mototurismo.library.repositories.video_assets import VideoAssetRepository
from modules.mototurismo.library.temporal_scope import (
    TemporalInterval, TemporalScope, TemporalStreamScope,
)
from modules.mototurismo.moments.service import MomentService


def _scope():
    return TemporalScope(
        schema_version=2,
        scope_kind="full",
        timebase="source_presentation_seconds",
        clock_origin="first_valid_video_pts",
        source_duration_seconds=30.0,
        requested=TemporalInterval(0.0, 30.0),
        processed_duration_seconds=30.0,
        streams={"video": TemporalStreamScope(
            coverage_intervals=(TemporalInterval(0.0, 30.0),),
            method="measured", measured=True,
        )},
    )


def _snapshot(connection, tmp_path, *, snapshot_id="snapshot-one", include_timeline=True):
    video = VideoAssetRepository(connection).create(
        "original.mp4", content_fingerprint="fingerprint", video_id="video-one"
    )
    observations = [
        EventObservation("fire", 5, "present", "object_detector", 0.91),
        EventObservation("fire", 7, "occluded", "object_detector", None),
        EventObservation("fire", 9, "present", "object_detector", 0.88),
    ]
    candidates = group_event_observations(observations, max_gap_seconds=5)
    payload = {"video_metadata": {"duration": 30.0}}
    if include_timeline:
        payload["event_timeline"] = {
            "schema": "mototurismo-event-timeline/1",
            "max_gap_seconds": 5,
            "observations": [item.to_dict() for item in observations],
            "candidates": [item.to_dict() for item in candidates],
        }
    envelope = {
        "snapshot_schema": "mototurismo-analysis/1",
        "snapshot_id": snapshot_id,
        "video_id": video.id,
        "source": {"content_fingerprint": "fingerprint"},
        "analysis": {
            "snapshot_id": snapshot_id,
            "video_id": video.id,
            "pipeline_version": "test",
            "analysis_key": snapshot_id,
        },
        "payload": payload,
    }
    payload_path = tmp_path / (snapshot_id + ".json")
    encoded = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    payload_path.write_text(encoded, encoding="utf-8")
    repository = AnalysisSnapshotRepository(connection)
    snapshot = repository.create(
        video_id=video.id,
        schema_version="mototurismo-analysis/1",
        pipeline_version="test",
        analysis_key=snapshot_id,
        payload_ref=payload_path,
        source_fingerprint="fingerprint",
        coverage={"video_metadata": "complete"},
        temporal_scope=_scope(),
        snapshot_id=snapshot_id,
    )
    return repository.complete(repository.validate(snapshot.id))


def test_generates_pending_review_moments_from_validated_snapshot(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        snapshot = _snapshot(connection, tmp_path)
        service = MomentService(connection)
        result = service.generate_from_snapshot(
            snapshot.id, category_map={"fire": ["incidentes", "estradas"]}
        )

        assert len(result.created_moments) == 1
        moment = result.created_moments[0]
        assert moment.video_id == snapshot.video_id
        assert moment.review_status == "pending_review"
        version = service.get_current_version(moment.id)
        assert (version.observed_start_seconds, version.observed_end_seconds) == (5, 9)
        assert (version.suggested_start_seconds, version.suggested_end_seconds) == (5, 9)
        assert [item.state for item in service.list_evidence(version.id)] == [
            "present", "occluded", "present"
        ]
        assert [item.role for item in service.list_categories(version.id)] == [
            "primary", "secondary"
        ]
        assert result.generation.withheld == ()


def test_generation_is_idempotent_for_same_snapshot_and_preserves_review_decision(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        snapshot = _snapshot(connection, tmp_path)
        service = MomentService(connection)
        first = service.generate_from_snapshot(
            snapshot.id, category_map={"fire": "incidentes"}
        )
        moment = service.approve(first.created_moments[0].id, actor="reviewer")

        second = service.generate_from_snapshot(
            snapshot.id, category_map={"fire": "paisagens"}
        )
        assert second.created_moments == ()
        assert second.existing_moment_ids == (moment.id,)
        assert service.get(moment.id).review_status == "approved"
        assert len(service.list_versions(moment.id)) == 1
        assert len(service.list_for_video(snapshot.video_id)) == 1


def test_generation_withholds_when_snapshot_has_no_event_timeline(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        snapshot = _snapshot(connection, tmp_path, include_timeline=False)
        result = MomentService(connection).generate_from_snapshot(
            snapshot.id, category_map={"fire": "incidentes"}
        )
        assert result.created_moments == ()
        assert result.generation.withheld[0][1] == "missing_event_timeline"


def test_generation_rejects_payload_changed_after_snapshot_validation(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        snapshot = _snapshot(connection, tmp_path)
        with open(snapshot.payload_ref, "a", encoding="utf-8") as payload:
            payload.write(" ")
        with pytest.raises(ValueError, match="checksum"):
            MomentService(connection).generate_from_snapshot(
                snapshot.id, category_map={"fire": "incidentes"}
            )


def test_generation_rejects_unvalidated_snapshot(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        video = VideoAssetRepository(connection).create(
            "original.mp4", content_fingerprint="fingerprint", video_id="video-one"
        )
        payload_path = tmp_path / "building.json"
        payload_path.write_text("{}", encoding="utf-8")
        snapshot = AnalysisSnapshotRepository(connection).create(
            video_id=video.id,
            schema_version="mototurismo-analysis/1",
            pipeline_version="test",
            analysis_key="building",
            payload_ref=payload_path,
            source_fingerprint="fingerprint",
            snapshot_id="building-snapshot",
        )
        with pytest.raises(ValueError, match="completed and validated"):
            MomentService(connection).generate_from_snapshot(
                snapshot.id, category_map={"fire": "incidentes"}
            )
