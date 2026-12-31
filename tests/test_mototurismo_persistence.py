from __future__ import annotations

import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from threading import Barrier
from pathlib import Path

import pytest

from modules.mototurismo.library import database
from modules.mototurismo.library.database import connect_database, migrate
from modules.mototurismo.library.errors import MigrationError, SnapshotError
from modules.mototurismo.library.entities import AnalysisSnapshot, SnapshotValidation
from modules.mototurismo.library.repositories.analysis_snapshots import (
    AnalysisSnapshotRepository,
)
from modules.mototurismo.library.migrations import v0001_initial
from modules.mototurismo.library.migrations import MIGRATIONS
from modules.mototurismo.library.migrations import v0005_temporal_scope_v2
from modules.mototurismo.library.repositories.analysis_snapshots import (
    _snapshot_record_checksum,
)
from modules.mototurismo.library.repositories.trips import TripRepository
from modules.mototurismo.library.repositories.video_assets import VideoAssetRepository
from modules.mototurismo.library.temporal_scope import (
    TemporalInterval,
    TemporalScope,
    TemporalStreamScope,
)


@pytest.fixture
def connection(tmp_path):
    db = connect_database(tmp_path / "library.sqlite3")
    try:
        yield db
    finally:
        db.close()


def _snapshot_payload(path: Path, snapshot_id: str, video_id: str) -> Path:
    path.write_text(
        json.dumps(
            {
                "snapshot_schema": "mototurismo-analysis/1",
                "analysis": {
                    "snapshot_id": snapshot_id,
                    "video_id": video_id,
                    "pipeline_version": "test",
                },
                "payload": {"video_metadata": {"duration": 12.0}},
            }
        ),
        encoding="utf-8",
    )
    return path


def _set_payload_source_fingerprint(path: str | Path, fingerprint):
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    payload["source"] = {"content_fingerprint": fingerprint}
    Path(path).write_text(json.dumps(payload), encoding="utf-8")


def _create_snapshot(
    repository: AnalysisSnapshotRepository,
    tmp_path: Path,
    video_id: str,
    snapshot_id: str,
    *,
    parent_snapshot_id: str | None = None,
    coverage: dict[str, str] | None = None,
    source_fingerprint: str | None = "source-fingerprint",
):
    payload = _snapshot_payload(
        tmp_path / f"{snapshot_id}.json", snapshot_id, video_id
    )
    return repository.create(
        video_id=video_id,
        schema_version="mototurismo-analysis/1",
        pipeline_version="test",
        analysis_key=f"analysis-{snapshot_id}",
        payload_ref=payload,
        coverage=coverage if coverage is not None else {"transcript": "complete"},
        source_fingerprint=source_fingerprint,
        parent_snapshot_id=parent_snapshot_id,
        snapshot_id=snapshot_id,
    )


def test_migrations_are_idempotent_and_recorded(connection):
    before = connection.execute(
        "SELECT version, name, checksum FROM schema_migrations"
    ).fetchall()

    migrate(connection)

    after = connection.execute(
        "SELECT version, name, checksum FROM schema_migrations"
    ).fetchall()
    assert [tuple(row) for row in after] == [tuple(row) for row in before]
    assert [
        (row["version"], row["name"], row["checksum"])
        for row in after
    ] == [
        (migration.VERSION, migration.NAME, migration.checksum())
        for migration in MIGRATIONS
    ]
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert connection.execute("PRAGMA recursive_triggers").fetchone()[0] == 1


def test_pending_migrations_migrate_a_database_with_v1_already_applied():
    connection = sqlite3.connect(":memory:", isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA recursive_triggers = ON")
        connection.execute(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                checksum TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        v0001_initial.upgrade(connection)
        connection.execute(
            """
            INSERT INTO schema_migrations(version, name, checksum, applied_at)
            VALUES (1, ?, ?, 'now')
            """,
            (v0001_initial.NAME, v0001_initial.checksum()),
        )
        connection.execute(
            """
            INSERT INTO video_assets(
                id, original_path, display_name, created_at, updated_at
            ) VALUES ('legacy-video', 'legacy.mp4', 'Legacy', 'now', 'now')
            """
        )
        connection.execute(
            """
            INSERT INTO analysis_snapshots(
                id, video_id, schema_version, pipeline_version, created_at,
                analysis_key, parameters_json, model_versions_json,
                coverage_json, status, validation_state
            ) VALUES (
                'legacy-snapshot', 'legacy-video', 'schema', 'pipeline', 'now',
                'legacy-key', '{}', '{}', '{}', 'building', 'pending'
            )
            """
        )
        connection.execute(
            """
            INSERT INTO analysis_snapshots(
                id, video_id, schema_version, pipeline_version, created_at,
                analysis_key, parameters_json, model_versions_json,
                coverage_json, status, validation_state
            ) VALUES (
                'legacy-completed', 'legacy-video', 'schema', 'pipeline', 'now',
                'legacy-completed', '{}', '{}', '{}', 'building', 'pending'
            )
            """
        )
        connection.execute(
            """
            UPDATE analysis_snapshots
            SET status = 'completed',
                validation_state = 'validated',
                payload_ref = ?,
                content_checksum = ?,
                completed_at = ?
            WHERE id = ?
            """,
            (
                "legacy-payload.json",
                "a" * 64,
                "legacy-completed-at",
                "legacy-completed",
            ),
        )

        migrate(connection)

        applied = connection.execute(
            "SELECT version, name, checksum FROM schema_migrations ORDER BY version"
        ).fetchall()
        assert [
            (row["version"], row["name"], row["checksum"])
            for row in applied
        ] == [
            (migration.VERSION, migration.NAME, migration.checksum())
            for migration in MIGRATIONS
        ]
        legacy_snapshot = AnalysisSnapshotRepository(connection).get(
            "legacy-snapshot"
        )
        assert legacy_snapshot is not None
        assert legacy_snapshot.scope_kind == "unknown"
        assert legacy_snapshot.temporal_scope is None
        legacy_completed = AnalysisSnapshotRepository(connection).get(
            "legacy-completed"
        )
        assert legacy_completed is not None
        assert legacy_completed.status == "completed"
        assert legacy_completed.scope_kind == "unknown"
        assert legacy_completed.temporal_scope is None
    finally:
        connection.close()


def test_migration_checksum_mismatch_is_rejected(connection):
    connection.execute(
        "UPDATE schema_migrations SET checksum = 'changed' WHERE version = 1"
    )

    with pytest.raises(MigrationError, match="does not match"):
        migrate(connection)


def test_migration_history_gap_is_rejected(connection):
    connection.execute("DELETE FROM schema_migrations WHERE version = 3")

    with pytest.raises(MigrationError, match="not contiguous"):
        migrate(connection)


@pytest.mark.parametrize(
    "scope_json",
    [
        "[]",
        "{}",
        '{"scope_kind":"partial"}',
        '{"schema_version":2,"scope_kind":"partial"}',
        '{"schema_version":1}',
        '{"schema_version":1,"scope_kind":"full"}',
    ],
)
@pytest.mark.parametrize("operation", ["insert", "update"])
def test_temporal_scope_migration_guards_reject_incomplete_or_inconsistent_json(
    connection, operation, scope_json
):
    video = VideoAssetRepository(connection).create("scope-guard.mp4")

    if operation == "update":
        connection.execute(
            """
            INSERT INTO analysis_snapshots(
                id, video_id, schema_version, pipeline_version, created_at,
                analysis_key, parameters_json, model_versions_json, coverage_json
            ) VALUES (
                'scope-guard', ?, 'schema', 'pipeline', 'now',
                'scope-guard', '{}', '{}', '{}'
            )
            """,
            (video.id,),
        )
        statement = """
            UPDATE analysis_snapshots
            SET scope_kind = 'partial', temporal_scope_json = ?
            WHERE id = 'scope-guard'
        """
        parameters = (scope_json,)
    else:
        statement = """
            INSERT INTO analysis_snapshots(
                id, video_id, schema_version, pipeline_version, created_at,
                analysis_key, parameters_json, model_versions_json, coverage_json,
                scope_kind, temporal_scope_json
            ) VALUES (
                'scope-guard', ?, 'schema', 'pipeline', 'now',
                'scope-guard', '{}', '{}', '{}', 'partial', ?
            )
        """
        parameters = (video.id, scope_json)

    with pytest.raises(sqlite3.IntegrityError, match="invalid temporal scope metadata"):
        connection.execute(statement, parameters)


def test_failed_migration_rolls_back_schema_changes(monkeypatch):
    class BrokenMigration:
        VERSION = 1
        NAME = "broken"

        @staticmethod
        def checksum():
            return "broken-checksum"

        @staticmethod
        def upgrade(connection):
            connection.execute("CREATE TABLE should_roll_back (id INTEGER)")
            raise RuntimeError("migration failed")

    connection = sqlite3.connect(":memory:", isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        monkeypatch.setattr(database, "MIGRATIONS", (BrokenMigration,))
        with pytest.raises(RuntimeError, match="migration failed"):
            migrate(connection)
        assert connection.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'table'
              AND name IN ('should_roll_back', 'schema_migrations')
            """
        ).fetchone() is None
    finally:
        connection.close()


def test_concurrent_connections_initialize_the_same_database(tmp_path):
    database_path = tmp_path / "concurrent" / "library.sqlite3"
    barrier = Barrier(2)

    def initialize():
        barrier.wait()
        connection = connect_database(database_path, timeout=10)
        try:
            return (
                connection.execute(
                    "SELECT version, name FROM schema_migrations"
                ).fetchall(),
                connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall(),
            )
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: initialize(), range(2)))

    assert [tuple(row) for row in results[0][0]] == [
        tuple(row) for row in results[1][0]
    ]
    assert [tuple(row) for row in results[0][1]] == [
        tuple(row) for row in results[1][1]
    ]
    assert [tuple(row) for row in results[0][0]] == [
        (1, "initial_library"),
        (2, "snapshot_integrity"),
        (3, "fingerprint_whitespace"),
        (4, "temporal_scope"),
        (5, "temporal_scope_v2"),
        (6, "coverage_evidence_history"),
        (7, "snapshot_coverage_results"),
        (8, "moment_candidates"),
        (9, "moment_evidence_details"),
        (10, "import_legacy_library_moments"),
        (11, "moment_proposal_matches"),
        (12, "pending_moment_proposals"),
        (13, "moment_proposal_resolution"),
        (14, "legacy_pending_proposals"),
        (15, "moment_proposal_resolution_action"),
    ]


def _partial_temporal_scope() -> TemporalScope:
    return TemporalScope(
        schema_version=1,
        scope_kind="partial",
        timebase="source_presentation_seconds",
        clock_origin="first_valid_video_pts",
        source_duration_seconds=3600.0,
        requested=TemporalInterval(120.0, 600.0),
        processed_duration_seconds=470.0,
        streams={
            "video": TemporalStreamScope(
                coverage=TemporalInterval(120.0, 590.0),
                method="verified_reencode",
                measured=True,
                frame_rate_mode="cfr",
                boundary_resolution_seconds=1 / 30,
                first_pts_seconds=120.0,
                last_pts_seconds=589.966667,
                sample_rate_hz=None,
            ),
            "audio": TemporalStreamScope(
                coverage=TemporalInterval(120.0, 600.0),
                method="verified_audio_trim",
                measured=True,
                frame_rate_mode=None,
                boundary_resolution_seconds=1 / 48000,
                first_pts_seconds=120.0,
                last_pts_seconds=599.999979,
                sample_rate_hz=48000,
            ),
        },
    )


def test_snapshot_temporal_scope_round_trips_and_is_in_record_checksum(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create(
        "source.mp4", content_fingerprint="source-fingerprint"
    )
    repository = AnalysisSnapshotRepository(connection)
    snapshot = repository.create(
        video_id=asset.id,
        schema_version="mototurismo-analysis/1",
        pipeline_version="test",
        analysis_key="scoped",
        payload_ref=_snapshot_payload(tmp_path / "scoped.json", "scoped", asset.id),
        temporal_scope=_partial_temporal_scope(),
        snapshot_id="scoped",
    )

    assert snapshot.scope_kind == "partial"
    assert snapshot.temporal_scope == _partial_temporal_scope()
    validation = repository.validate(snapshot.id)

    changed_scope = _partial_temporal_scope().to_dict()
    changed_scope["streams"]["video"]["method"] = "different_verified_method"
    connection.execute(
        """
        UPDATE analysis_snapshots
        SET temporal_scope_json = ?
        WHERE id = ?
        """,
        (json.dumps(changed_scope), snapshot.id),
    )
    with pytest.raises(SnapshotError, match="metadata changed"):
        repository.complete(validation)


def test_snapshot_temporal_scope_rejects_inconsistent_entity_fields():
    values = {
        "id": "snapshot",
        "video_id": "video",
        "parent_snapshot_id": None,
        "schema_version": "schema",
        "pipeline_version": "pipeline",
        "created_at": "now",
        "completed_at": None,
        "source_fingerprint": None,
        "analysis_key": "key",
        "parameters": {},
        "model_versions": {},
        "device": "CPU",
        "coverage": {},
        "payload_ref": None,
        "content_checksum": None,
        "status": "building",
        "validation_state": "pending",
        "validation_error": None,
    }

    with pytest.raises(ValueError, match="requires temporal_scope=None"):
        AnalysisSnapshot(
            **values,
            scope_kind="unknown",
            temporal_scope=_partial_temporal_scope(),
        )
    with pytest.raises(ValueError, match="must match"):
        AnalysisSnapshot(
            **values,
            scope_kind="full",
            temporal_scope=_partial_temporal_scope(),
        )


def _scope_v2_document() -> dict:
    document = _partial_temporal_scope().to_dict()
    document["schema_version"] = 2
    for stream in document["streams"].values():
        stream["coverage_intervals"] = [stream.pop("coverage")]
    return document


def test_v5_guards_accept_valid_v1_and_v2_payloads(connection):
    video = VideoAssetRepository(connection).create("scope-v1-v2.mp4")
    documents = (
        (1, _partial_temporal_scope().to_dict()),
        (2, _scope_v2_document()),
    )
    for version, document in documents:
        connection.execute(
            """
            INSERT INTO analysis_snapshots(
                id, video_id, schema_version, pipeline_version, created_at,
                analysis_key, parameters_json, model_versions_json, coverage_json,
                scope_kind, temporal_scope_json
            ) VALUES (?, ?, 'schema', 'pipeline', 'now', ?, '{}', '{}', '{}',
                      'partial', ?)
            """,
            (
                f"valid-scope-v{version}",
                video.id,
                f"valid-scope-v{version}",
                json.dumps(document, separators=(",", ":")),
            ),
        )

    for version, document in documents:
        raw = connection.execute(
            "SELECT temporal_scope_json FROM analysis_snapshots WHERE id = ?",
            (f"valid-scope-v{version}",),
        ).fetchone()[0]
        assert json.loads(raw) == document
        connection.execute(
            "UPDATE analysis_snapshots SET temporal_scope_json = ? WHERE id = ?",
            (raw, f"valid-scope-v{version}"),
        )
        assert AnalysisSnapshotRepository(connection).get(
            f"valid-scope-v{version}"
        ).temporal_scope.schema_version == version


def test_unknown_scope_persists_as_null_json(connection, tmp_path):
    video = VideoAssetRepository(connection).create("unknown-scope.mp4")
    snapshot = _create_snapshot(
        AnalysisSnapshotRepository(connection),
        tmp_path,
        video.id,
        "unknown-scope",
    )
    assert snapshot.scope_kind == "unknown"
    assert snapshot.temporal_scope is None
    assert connection.execute(
        "SELECT temporal_scope_json FROM analysis_snapshots WHERE id = ?",
        (snapshot.id,),
    ).fetchone()[0] is None


@pytest.mark.parametrize("scope_json", ["{", "[]", '{"schema_version":2}'])
def test_v5_guards_reject_malformed_or_structurally_incomplete_payloads(
    connection, scope_json
):
    video = VideoAssetRepository(connection).create("invalid-scope.mp4")
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT INTO analysis_snapshots(
                id, video_id, schema_version, pipeline_version, created_at,
                analysis_key, parameters_json, model_versions_json, coverage_json,
                scope_kind, temporal_scope_json
            ) VALUES ('invalid-scope', ?, 'schema', 'pipeline', 'now',
                      'invalid-scope', '{}', '{}', '{}', 'partial', ?)
            """,
            (video.id, scope_json),
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("measured", "true"),
        ("limitations", {}),
    ],
)
def test_v5_guards_reject_invalid_required_stream_field_types(
    connection, field, value
):
    video = VideoAssetRepository(connection).create("invalid-scope-field.mp4")
    document = _scope_v2_document()
    document["streams"]["video"][field] = value
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT INTO analysis_snapshots(
                id, video_id, schema_version, pipeline_version, created_at,
                analysis_key, parameters_json, model_versions_json, coverage_json,
                scope_kind, temporal_scope_json
            ) VALUES ('invalid-scope-field', ?, 'schema', 'pipeline', 'now',
                      'invalid-scope-field', '{}', '{}', '{}', 'partial', ?)
            """,
            (video.id, json.dumps(document)),
        )


@pytest.mark.parametrize("operation", ["insert", "update"])
def test_v5_guards_reject_unmeasured_v2_stream_with_coverage(
    connection, operation
):
    video = VideoAssetRepository(connection).create("unmeasured-v2-scope.mp4")
    document = _scope_v2_document()
    document["streams"]["video"]["measured"] = False
    encoded = json.dumps(document)

    if operation == "update":
        connection.execute(
            """
            INSERT INTO analysis_snapshots(
                id, video_id, schema_version, pipeline_version, created_at,
                analysis_key, parameters_json, model_versions_json, coverage_json,
                scope_kind, temporal_scope_json
            ) VALUES (
                'unmeasured-v2-scope', ?, 'schema', 'pipeline', 'now',
                'unmeasured-v2-scope', '{}', '{}', '{}', 'partial', ?
            )
            """,
            (video.id, json.dumps(_scope_v2_document())),
        )
        statement = """
            UPDATE analysis_snapshots
            SET temporal_scope_json = ?
            WHERE id = 'unmeasured-v2-scope'
        """
        parameters = (encoded,)
    else:
        statement = """
            INSERT INTO analysis_snapshots(
                id, video_id, schema_version, pipeline_version, created_at,
                analysis_key, parameters_json, model_versions_json, coverage_json,
                scope_kind, temporal_scope_json
            ) VALUES (
                'unmeasured-v2-scope', ?, 'schema', 'pipeline', 'now',
                'unmeasured-v2-scope', '{}', '{}', '{}', 'partial', ?
            )
        """
        parameters = (video.id, encoded)

    with pytest.raises(
        sqlite3.IntegrityError, match="invalid temporal scope metadata"
    ):
        connection.execute(statement, parameters)


def test_v5_migration_preserves_existing_v1_scope_payload_exactly():
    connection = sqlite3.connect(":memory:", isolation_level=None)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        for migration in MIGRATIONS[:4]:
            migration.upgrade(connection)
        connection.execute(
            """
            INSERT INTO video_assets(
                id, original_path, display_name, created_at, updated_at
            ) VALUES ('legacy-scope-video', 'legacy.mp4', 'Legacy', 'now', 'now')
            """
        )
        payload = json.dumps(
            _partial_temporal_scope().to_dict(),
            separators=(",", ":"),
        )
        connection.execute(
            """
            INSERT INTO analysis_snapshots(
                id, video_id, schema_version, pipeline_version, created_at,
                analysis_key, parameters_json, model_versions_json, coverage_json,
                scope_kind, temporal_scope_json
            ) VALUES (
                'legacy-scope', 'legacy-scope-video', 'schema', 'pipeline',
                'now', 'legacy-scope', '{}', '{}', '{}', 'partial', ?
            )
            """,
            (payload,),
        )
        before = connection.execute(
            "SELECT temporal_scope_json FROM analysis_snapshots WHERE id = 'legacy-scope'"
        ).fetchone()[0]

        v0005_temporal_scope_v2.upgrade(connection)

        after = connection.execute(
            "SELECT temporal_scope_json FROM analysis_snapshots WHERE id = 'legacy-scope'"
        ).fetchone()[0]
        assert after == before == payload
    finally:
        connection.close()


def test_snapshot_checksum_changes_for_each_v2_coverage_interval(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create("multi-coverage.mp4")
    scope = TemporalScope(
        scope_kind="partial",
        timebase="source_presentation_seconds",
        clock_origin="first_valid_video_pts",
        source_duration_seconds=10.0,
        requested=TemporalInterval(0.0, 10.0),
        processed_duration_seconds=5.0,
        streams={
            "video": TemporalStreamScope(
                coverage_intervals=(
                    TemporalInterval(0.0, 3.0),
                    TemporalInterval(5.0, 10.0),
                ),
                method="verified_reencode",
                measured=True,
                frame_rate_mode="cfr",
                boundary_resolution_seconds=None,
                first_pts_seconds=None,
                last_pts_seconds=None,
                sample_rate_hz=None,
            ),
            "audio": TemporalStreamScope(
                coverage_intervals=(
                    TemporalInterval(1.0, 6.0),
                    TemporalInterval(8.0, 10.0),
                ),
                method="verified_audio_trim",
                measured=True,
                frame_rate_mode=None,
                boundary_resolution_seconds=None,
                first_pts_seconds=None,
                last_pts_seconds=None,
                sample_rate_hz=48000,
            ),
        },
    )
    repository = AnalysisSnapshotRepository(connection)
    snapshot = repository.create(
        video_id=asset.id,
        schema_version="mototurismo-analysis/1",
        pipeline_version="test",
        analysis_key="multi-coverage",
        payload_ref=_snapshot_payload(
            tmp_path / "multi-coverage.json", "multi-coverage", asset.id
        ),
        temporal_scope=scope,
        snapshot_id="multi-coverage",
    )
    baseline = _snapshot_record_checksum(snapshot)

    for stream_name, interval_index, field, value, duration in (
        ("video", 0, "start_seconds", 0.25, 5.0),
        ("video", 1, "end_seconds", 9.5, 4.5),
        ("audio", 0, "start_seconds", 1.25, 4.75),
        ("audio", 1, "end_seconds", 9.5, 4.5),
    ):
        changed_document = scope.to_dict()
        changed_document["streams"][stream_name]["coverage_intervals"][
            interval_index
        ][field] = value
        changed_document["processed_duration_seconds"] = duration
        changed_scope = TemporalScope.from_dict(changed_document)
        changed_snapshot = replace(snapshot, temporal_scope=changed_scope)
        assert _snapshot_record_checksum(changed_snapshot) != baseline


def test_trip_and_video_asset_persist_without_touching_original(
    connection, tmp_path
):
    trips = TripRepository(connection)
    videos = VideoAssetRepository(connection)
    trip = trips.create("Viagem", date_start="2026-12-01", notes="notas")
    original = tmp_path / "offline" / "original.mp4"
    asset = videos.create(
        original,
        trip_id=trip.id,
        display_name="Original",
        duration=12.5,
        fps=29.97,
        width=1920,
        height=1080,
        file_size=500,
    )

    assert not original.exists()
    assert asset.original_path == str(original)
    assert videos.list_for_trip(trip.id) == [asset]
    assert trips.get(trip.id) == trip

    relinked_path = tmp_path / "new-location.mp4"
    updated = videos.relink(asset.id, relinked_path, content_fingerprint="fp")
    assert updated.original_path == str(relinked_path)
    assert not relinked_path.exists()

    with pytest.raises(sqlite3.IntegrityError):
        trips.delete(trip.id)


def test_video_asset_rejects_invalid_metadata_and_unknown_trip(connection):
    videos = VideoAssetRepository(connection)

    with pytest.raises(ValueError, match="duration"):
        videos.create("clip.mp4", duration=float("nan"))
    with pytest.raises(ValueError, match="boolean"):
        videos.create("clip.mp4", duration=True)
    with pytest.raises(sqlite3.IntegrityError):
        videos.create("clip.mp4", trip_id="missing-trip")


@pytest.mark.parametrize("timeout", [-1, float("inf"), float("-inf"), float("nan"), "5", None])
def test_connect_database_rejects_invalid_timeout_before_creating_database(
    timeout, tmp_path
):
    path = tmp_path / "invalid-timeout.sqlite3"
    with pytest.raises(ValueError, match="timeout"):
        connect_database(path, timeout=timeout)
    assert not path.exists()


def test_connect_database_preserves_busy_timeout(tmp_path):
    connection = connect_database(tmp_path / "busy.sqlite3", timeout=1.25)
    try:
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 1250
    finally:
        connection.close()


def test_nested_transactions_are_rejected_without_aborting_outer_transaction(
    connection,
):
    with database.transaction(connection):
        with pytest.raises(sqlite3.ProgrammingError, match="Nested transactions"):
            with database.transaction(connection):
                pass
        connection.execute(
            "INSERT INTO trips(id, name, notes, created_at, updated_at) "
            "VALUES ('nested-test', 'Valid', '', 'now', 'now')"
        )
    assert TripRepository(connection).get("nested-test") is not None


def test_transaction_commit_failure_rolls_back_and_preserves_original_exception(
    connection,
):
    class CommitFailure:
        def __init__(self, wrapped):
            self.wrapped = wrapped
            self.error = RuntimeError("injected commit failure")

        @property
        def in_transaction(self):
            return self.wrapped.in_transaction

        def execute(self, *args, **kwargs):
            return self.wrapped.execute(*args, **kwargs)

        def commit(self):
            raise self.error

        def rollback(self):
            return self.wrapped.rollback()

    failing = CommitFailure(connection)
    with pytest.raises(RuntimeError, match="injected commit failure") as raised:
        with database.transaction(failing):
            connection.execute(
                "INSERT INTO trips(id, name, notes, created_at, updated_at) "
                "VALUES ('commit-failure', 'Rollback', '', 'now', 'now')"
            )

    assert raised.value is failing.error
    assert not connection.in_transaction
    assert TripRepository(connection).get("commit-failure") is None
    TripRepository(connection).create("Connection remains usable")


def test_trip_validates_text_and_optional_fields(connection):
    trips = TripRepository(connection)
    with pytest.raises(ValueError, match="Trip name must be a string"):
        trips.create(None)
    with pytest.raises(ValueError, match="Trip name must be a string"):
        trips.create(42)
    with pytest.raises(ValueError, match="Trip name must not be empty"):
        trips.create(" \t ")
    with pytest.raises(ValueError, match="Trip notes must be a string"):
        trips.create("Trip", notes=None)
    with pytest.raises(ValueError, match="Trip start date"):
        trips.create("Trip", date_start=42)

    created = trips.create("  Trip  ", notes="", date_start=None, date_end=None)
    assert created.name == "Trip"
    assert created.notes == ""
    with pytest.raises(ValueError, match="Trip name must be a string"):
        trips.update(
            created.id, name=None, date_start=None, date_end=None, notes=""
        )
    with pytest.raises(ValueError, match="Trip end date"):
        trips.update(
            created.id, name="Trip", date_start=None, date_end=object(), notes=""
        )


@pytest.mark.parametrize(
    "valid_date",
    ["2026-02-28", "2024-02-29", "2000-01-01"],
)
def test_trip_accepts_valid_iso_calendar_dates(connection, valid_date):
    trip = TripRepository(connection).create(
        "Date", date_start=valid_date, date_end=valid_date
    )
    assert trip.date_start == valid_date
    assert trip.date_end == valid_date


@pytest.mark.parametrize(
    "invalid_date",
    ["2026-02-30", "2026-13-01", "02/03/2026", "20260203", "2026-2-03", ""],
)
def test_trip_rejects_invalid_or_ambiguous_dates(connection, invalid_date):
    with pytest.raises(ValueError, match="ISO YYYY-MM-DD"):
        TripRepository(connection).create("Date", date_start=invalid_date)


def test_trip_date_fields_remain_optional_and_nullable(connection):
    trip = TripRepository(connection).create("Undated")
    assert trip.date_start is None
    assert trip.date_end is None


def test_trip_update_validates_dates_and_keeps_nulls(connection):
    trips = TripRepository(connection)
    trip = trips.create("Trip", date_start="2026-01-02", date_end="2026-01-03")
    updated = trips.update(
        trip.id, name="Trip", date_start=None, date_end=None, notes=""
    )
    assert updated.date_start is None
    assert updated.date_end is None
    with pytest.raises(ValueError, match="ISO YYYY-MM-DD"):
        trips.update(
            trip.id, name="Trip", date_start="2026-02-30", date_end=None, notes=""
        )


def test_paths_bytes_and_empty_values_are_validated(connection, tmp_path):
    videos = VideoAssetRepository(connection)
    asset = videos.create(os.fsencode(tmp_path / "clip.mp4"))
    assert asset.original_path == str(tmp_path / "clip.mp4")

    for path in (b"", "", " \t "):
        with pytest.raises(ValueError, match="path must not be empty"):
            videos.create(path)
    with pytest.raises(ValueError, match="must not be empty"):
        AnalysisSnapshotRepository(connection).create(
            video_id=asset.id,
            schema_version="schema",
            pipeline_version="pipeline",
            analysis_key="analysis",
            payload_ref=b" ",
        )


@pytest.mark.parametrize("fingerprint", ["", "  "])
def test_empty_fingerprints_are_rejected(connection, fingerprint):
    videos = VideoAssetRepository(connection)
    with pytest.raises(ValueError, match="content_fingerprint"):
        videos.create("clip.mp4", content_fingerprint=fingerprint)
    asset = videos.create("valid.mp4")
    with pytest.raises(ValueError, match="content_fingerprint"):
        videos.relink(asset.id, "moved.mp4", content_fingerprint=fingerprint)


def test_snapshot_metadata_dataclasses_are_deeply_immutable(connection, tmp_path):
    asset = VideoAssetRepository(connection).create(
        "source.mp4", content_fingerprint="source-fingerprint"
    )
    parameters = {"nested": {"values": [1, 2]}}
    models = {"detector": {"version": "1"}}
    coverage = {"transcript": "complete"}
    snapshot = AnalysisSnapshotRepository(connection).create(
        video_id=asset.id,
        schema_version="schema",
        pipeline_version="pipeline",
        analysis_key="key",
        payload_ref=_snapshot_payload(tmp_path / "entity.json", "entity", asset.id),
        parameters=parameters,
        model_versions=models,
        coverage=coverage,
    )
    validation_coverage = {"transcript": "complete"}
    validation = SnapshotValidation(
        snapshot_id=snapshot.id,
        payload_ref=snapshot.payload_ref,
        content_checksum="a" * 64,
        coverage=validation_coverage,
        record_checksum="b" * 64,
    )

    snapshot_dict = asdict(snapshot)
    validation_dict = asdict(validation)
    assert isinstance(snapshot_dict["parameters"], dict)
    assert isinstance(validation_dict["coverage"], dict)
    json.dumps(snapshot_dict)
    json.dumps(validation_dict)
    snapshot_dict["parameters"]["nested"]["values"] = [9]
    snapshot_dict["model_versions"]["detector"]["version"] = "changed-copy"
    validation_dict["coverage"]["transcript"] = "partial-copy"

    parameters["nested"]["values"].append(3)
    models["detector"]["version"] = "changed"
    coverage["transcript"] = "partial"
    validation_coverage["transcript"] = "partial"
    assert snapshot.parameters["nested"]["values"] == (1, 2)
    assert snapshot.model_versions["detector"]["version"] == "1"
    assert snapshot.coverage["transcript"] == "complete"
    assert validation.coverage["transcript"] == "complete"
    with pytest.raises(TypeError):
        snapshot.parameters["nested"]["new"] = "value"
    with pytest.raises(TypeError):
        snapshot.model_versions["detector"]["version"] = "changed-directly"
    with pytest.raises(TypeError):
        validation.coverage["transcript"] = "partial"


@pytest.mark.parametrize(
    "invalid_metadata",
    [
        {"mutable": bytearray(b"value")},
        {1: "non-string object key"},
        {"nested": {1: "non-string nested key"}},
        {"unsupported": {"set"}},
    ],
)
def test_snapshot_metadata_rejects_non_json_values(
    connection, tmp_path, invalid_metadata
):
    asset = VideoAssetRepository(connection).create("source.mp4")
    with pytest.raises((TypeError, ValueError), match="JSON-compatible|keys|metadata"):
        AnalysisSnapshotRepository(connection).create(
            video_id=asset.id,
            schema_version="schema",
            pipeline_version="pipeline",
            analysis_key="key",
            payload_ref=_snapshot_payload(
                tmp_path / "invalid-metadata.json", "invalid", asset.id
            ),
            parameters=invalid_metadata,
        )


def test_snapshot_entities_reject_mutable_unknown_and_circular_values():
    circular = []
    circular.append(circular)
    with pytest.raises(TypeError, match="JSON-compatible"):
        AnalysisSnapshot(
            id="snapshot",
            video_id="video",
            parent_snapshot_id=None,
            schema_version="schema",
            pipeline_version="pipeline",
            created_at="now",
            completed_at=None,
            source_fingerprint=None,
            analysis_key="key",
            parameters={"unknown": bytearray(b"value")},
            model_versions={},
            device="CPU",
            coverage={},
            payload_ref=None,
            content_checksum=None,
            status="building",
            validation_state="pending",
            validation_error=None,
        )
    with pytest.raises(ValueError, match="circular"):
        AnalysisSnapshot(
            id="snapshot",
            video_id="video",
            parent_snapshot_id=None,
            schema_version="schema",
            pipeline_version="pipeline",
            created_at="now",
            completed_at=None,
            source_fingerprint=None,
            analysis_key="key",
            parameters={"cycle": circular},
            model_versions={},
            device="CPU",
            coverage={},
            payload_ref=None,
            content_checksum=None,
            status="building",
            validation_state="pending",
            validation_error=None,
        )


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), float("-inf")])
def test_snapshot_metadata_rejects_non_finite_json_numbers(
    connection, invalid, tmp_path
):
    asset = VideoAssetRepository(connection).create(
        "source.mp4", content_fingerprint="source-fingerprint"
    )
    with pytest.raises(ValueError):
        AnalysisSnapshotRepository(connection).create(
            video_id=asset.id,
            schema_version="schema",
            pipeline_version="pipeline",
            analysis_key="key",
            payload_ref=_snapshot_payload(tmp_path / "non-finite.json", "nf", asset.id),
            parameters={"invalid": invalid},
        )


def test_snapshot_rejects_non_string_required_metadata(connection, tmp_path):
    asset = VideoAssetRepository(connection).create("source.mp4")
    snapshots = AnalysisSnapshotRepository(connection)
    payload = _snapshot_payload(tmp_path / "bad-metadata.json", "bad", asset.id)
    for field in ("schema_version", "pipeline_version", "analysis_key"):
        values = {
            "schema_version": "schema",
            "pipeline_version": "pipeline",
            "analysis_key": "key",
            "video_id": asset.id,
            "payload_ref": payload,
        }
        values[field] = None
        with pytest.raises(ValueError, match=field):
            snapshots.create(**values)


def test_snapshot_rejects_undefined_coverage_state(connection, tmp_path):
    asset = VideoAssetRepository(connection).create("source.mp4")
    with pytest.raises(ValueError, match="defined states"):
        AnalysisSnapshotRepository(connection).create(
            video_id=asset.id,
            schema_version="schema",
            pipeline_version="pipeline",
            analysis_key="key",
            payload_ref=_snapshot_payload(tmp_path / "coverage.json", "coverage", asset.id),
            coverage={"transcript": "unknown"},
        )


def test_snapshot_payload_rejects_non_standard_json_numbers(connection, tmp_path):
    asset = VideoAssetRepository(connection).create("source.mp4")
    payload = tmp_path / "invalid-json.json"
    payload.write_text(
        '{"snapshot_schema":"schema","analysis":{"pipeline_version":"pipeline"},'
        '"payload":{"duration":NaN}}',
        encoding="utf-8",
    )
    snapshot = AnalysisSnapshotRepository(connection).create(
        video_id=asset.id,
        schema_version="schema",
        pipeline_version="pipeline",
        analysis_key="key",
        payload_ref=payload,
    )
    with pytest.raises(SnapshotError, match="invalid JSON"):
        AnalysisSnapshotRepository(connection).validate(snapshot.id)


def test_snapshot_must_be_validated_then_explicitly_activated(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create(
        "source.mp4", content_fingerprint="source-fingerprint"
    )
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(
        snapshots, tmp_path, asset.id, "snapshot-1",
        coverage={"transcript": "complete", "objects": "partial"},
    )

    assert snapshot.status == "building"
    assert snapshots.active_for_video(asset.id) is None
    with pytest.raises(SnapshotError, match="coverage"):
        snapshots.validate(snapshot.id, required_coverage=["objects"])

    validation = snapshots.validate(snapshot.id, required_coverage=["transcript"])
    completed = snapshots.complete(validation)
    assert completed.status == "completed"
    assert completed.validation_state == "validated"
    assert completed.device == "CPU"
    assert snapshots.active_for_video(asset.id) is None

    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        connection.execute(
            "UPDATE analysis_snapshots SET analysis_key = 'changed' WHERE id = ?",
            (snapshot.id,),
        )
    with pytest.raises(sqlite3.IntegrityError, match="cannot be deleted"):
        connection.execute(
            "DELETE FROM analysis_snapshots WHERE id = ?", (snapshot.id,)
        )

    activated = snapshots.activate(
        asset.id, snapshot.id, required_coverage=["transcript"]
    )
    assert activated.active_snapshot_id == snapshot.id
    assert snapshots.active_for_video(asset.id).id == snapshot.id


def test_payload_fingerprint_must_match_catalog_during_validation(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create(
        "source.mp4", content_fingerprint="catalog-fingerprint"
    )
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(snapshots, tmp_path, asset.id, "fp-validate")
    _set_payload_source_fingerprint(snapshot.payload_ref, "different-fingerprint")

    with pytest.raises(SnapshotError, match="source fingerprint"):
        snapshots.validate(snapshot.id)


def test_payload_fingerprint_is_optional_for_legacy_envelopes(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create(
        "source.mp4", content_fingerprint="catalog-fingerprint"
    )
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(snapshots, tmp_path, asset.id, "legacy-fp")
    validation = snapshots.validate(snapshot.id)
    assert snapshots.complete(validation).status == "completed"


def test_completion_rechecks_payload_fingerprint_after_validation(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create(
        "source.mp4", content_fingerprint="catalog-fingerprint"
    )
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(snapshots, tmp_path, asset.id, "fp-complete")
    validation = snapshots.validate(snapshot.id)
    _set_payload_source_fingerprint(snapshot.payload_ref, "different-fingerprint")

    with pytest.raises(SnapshotError, match="source fingerprint"):
        snapshots.complete(validation)
    assert snapshots.get(snapshot.id).status == "building"


def test_activation_rechecks_payload_fingerprint(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create(
        "source.mp4", content_fingerprint="catalog-fingerprint"
    )
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(
        snapshots, tmp_path, asset.id, "fp-activate",
        source_fingerprint="catalog-fingerprint",
    )
    _set_payload_source_fingerprint(snapshot.payload_ref, "catalog-fingerprint")
    completed = snapshots.complete(snapshots.validate(snapshot.id))
    _set_payload_source_fingerprint(
        completed.payload_ref, "different-fingerprint"
    )

    with pytest.raises(SnapshotError, match="source fingerprint"):
        snapshots.activate(asset.id, completed.id)
    assert snapshots.active_for_video(asset.id) is None


def test_snapshot_metadata_cannot_change_after_validation(connection, tmp_path):
    asset = VideoAssetRepository(connection).create("source.mp4")
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(snapshots, tmp_path, asset.id, "metadata")
    validation = snapshots.validate(snapshot.id)
    connection.execute(
        "UPDATE analysis_snapshots SET source_fingerprint = 'changed' WHERE id = ?",
        (snapshot.id,),
    )

    with pytest.raises(SnapshotError, match="metadata changed"):
        snapshots.complete(validation)
    assert snapshots.get(snapshot.id).status == "building"


def test_sql_guards_reject_unvalidated_and_cross_video_active_snapshots(
    connection, tmp_path
):
    assets = VideoAssetRepository(connection)
    snapshots = AnalysisSnapshotRepository(connection)
    first = assets.create("first.mp4")
    second = assets.create("second.mp4")
    building = _create_snapshot(snapshots, tmp_path, first.id, "building")

    with pytest.raises(sqlite3.IntegrityError, match="validated"):
        connection.execute(
            "UPDATE video_assets SET active_snapshot_id = ? WHERE id = ?",
            (building.id, first.id),
        )

    validated = snapshots.complete(snapshots.validate(building.id))
    with pytest.raises(sqlite3.IntegrityError, match="match this video"):
        connection.execute(
            "UPDATE video_assets SET active_snapshot_id = ? WHERE id = ?",
            (validated.id, second.id),
        )


def test_sql_guard_rejects_active_snapshot_with_different_fingerprint(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create(
        "source.mp4", content_fingerprint="current-fingerprint"
    )
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(
        snapshots,
        tmp_path,
        asset.id,
        "different-fingerprint",
        source_fingerprint="old-fingerprint",
    )
    snapshot = snapshots.complete(snapshots.validate(snapshot.id))

    with pytest.raises(sqlite3.IntegrityError, match="match this video"):
        connection.execute(
            "UPDATE video_assets SET active_snapshot_id = ? WHERE id = ?",
            (snapshot.id, asset.id),
        )


def test_activation_rechecks_payload_checksum_and_preserves_old_active(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create(
        "source.mp4", content_fingerprint="source-fingerprint"
    )
    snapshots = AnalysisSnapshotRepository(connection)
    first = _create_snapshot(snapshots, tmp_path, asset.id, "first")
    first = snapshots.complete(snapshots.validate(first.id))
    snapshots.activate(asset.id, first.id)

    second = _create_snapshot(
        snapshots, tmp_path, asset.id, "second", parent_snapshot_id=first.id
    )
    second = snapshots.complete(snapshots.validate(second.id))
    payload = json.loads(Path(second.payload_ref).read_text(encoding="utf-8"))
    payload["payload"]["video_metadata"]["duration"] = 13.0
    Path(second.payload_ref).write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(SnapshotError, match="checksum"):
        snapshots.activate(asset.id, second.id)
    assert snapshots.active_for_video(asset.id).id == first.id


def test_active_snapshot_reports_intact_missing_and_changed_payloads(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create("source.mp4")
    snapshots = AnalysisSnapshotRepository(connection)

    intact = _create_snapshot(
        snapshots, tmp_path, asset.id, "integrity-intact",
        source_fingerprint=None,
    )
    intact = snapshots.complete(snapshots.validate(intact.id))
    snapshots.activate(asset.id, intact.id)
    assert snapshots.payload_integrity(intact.id) == "intact"
    assert snapshots.active_for_video(asset.id).id == intact.id

    Path(intact.payload_ref).write_text('{"tampered": true}', encoding="utf-8")
    assert snapshots.payload_integrity(intact.id) == "checksum_mismatch"
    with pytest.raises(SnapshotError, match="checksum"):
        snapshots.active_for_video(asset.id)

    Path(intact.payload_ref).unlink()
    assert snapshots.payload_integrity(intact.id) == "missing"
    with pytest.raises(SnapshotError, match="missing"):
        snapshots.active_for_video(asset.id)


def test_relink_preserves_active_snapshot_only_for_same_fingerprint(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create(
        "source.mp4", content_fingerprint="same-source"
    )
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(
        snapshots,
        tmp_path,
        asset.id,
        "same-source-snapshot",
        source_fingerprint="same-source",
    )
    snapshot = snapshots.complete(snapshots.validate(snapshot.id))
    snapshots.activate(asset.id, snapshot.id)

    videos = VideoAssetRepository(connection)
    with pytest.raises(sqlite3.IntegrityError, match="active snapshot"):
        connection.execute(
            "UPDATE video_assets SET content_fingerprint = ? WHERE id = ?",
            ("different-source", asset.id),
        )
    assert videos.get(asset.id).active_snapshot_id == snapshot.id
    unchanged = videos.relink(
        asset.id, "moved.mp4", content_fingerprint="same-source"
    )
    assert unchanged.active_snapshot_id == snapshot.id
    changed = videos.relink(
        asset.id, "replaced.mp4", content_fingerprint="different-source"
    )
    assert changed.active_snapshot_id is None


def test_relink_without_fingerprint_invalidates_active_snapshot(connection, tmp_path):
    asset = VideoAssetRepository(connection).create(
        "source.mp4", content_fingerprint="known-source"
    )
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(
        snapshots, tmp_path, asset.id, "relink-without-fingerprint",
        source_fingerprint="known-source",
    )
    snapshot = snapshots.complete(snapshots.validate(snapshot.id))
    snapshots.activate(asset.id, snapshot.id)

    relinked = VideoAssetRepository(connection).relink(asset.id, "moved.mp4")

    assert relinked.content_fingerprint is None
    assert relinked.active_snapshot_id is None


def test_activation_rejects_relinked_source_and_preserves_active_snapshot(
    connection, tmp_path
):
    videos = VideoAssetRepository(connection)
    asset = videos.create("source.mp4", content_fingerprint="fingerprint-old")
    snapshots = AnalysisSnapshotRepository(connection)

    old_source = _create_snapshot(
        snapshots,
        tmp_path,
        asset.id,
        "snapshot-old-source",
        source_fingerprint="fingerprint-old",
    )
    old_source = snapshots.complete(snapshots.validate(old_source.id))
    videos.relink(
        asset.id, "moved.mp4", content_fingerprint="fingerprint-new"
    )

    current_source = _create_snapshot(
        snapshots,
        tmp_path,
        asset.id,
        "snapshot-current-source",
        source_fingerprint="fingerprint-new",
    )
    current_source = snapshots.complete(snapshots.validate(current_source.id))
    snapshots.activate(asset.id, current_source.id)

    with pytest.raises(SnapshotError, match="fingerprint"):
        snapshots.activate(asset.id, old_source.id)

    assert snapshots.active_for_video(asset.id).id == current_source.id


@pytest.mark.parametrize(
    ("video_fingerprint", "snapshot_fingerprint"),
    [("video-fingerprint", None), (None, "snapshot-fingerprint")],
)
def test_activation_requires_exact_fingerprint_including_null(
    connection, tmp_path, video_fingerprint, snapshot_fingerprint
):
    videos = VideoAssetRepository(connection)
    asset = videos.create("source.mp4", content_fingerprint=video_fingerprint)
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(
        snapshots,
        tmp_path,
        asset.id,
        "fingerprint-null-case",
        source_fingerprint=snapshot_fingerprint,
    )
    snapshot = snapshots.complete(snapshots.validate(snapshot.id))

    with pytest.raises(SnapshotError, match="fingerprint"):
        snapshots.activate(asset.id, snapshot.id)
    assert videos.get(asset.id).active_snapshot_id is None


def test_activation_allows_equal_missing_fingerprints(connection, tmp_path):
    asset = VideoAssetRepository(connection).create("source.mp4")
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(
        snapshots, tmp_path, asset.id, "both-fingerprints-absent",
        source_fingerprint=None,
    )
    snapshot = snapshots.complete(snapshots.validate(snapshot.id))

    assert snapshots.activate(asset.id, snapshot.id).active_snapshot_id == snapshot.id


def test_database_guards_snapshot_json_fingerprint_and_checksum(connection, tmp_path):
    asset = VideoAssetRepository(connection).create("source.mp4")
    snapshot = _create_snapshot(
        AnalysisSnapshotRepository(connection), tmp_path, asset.id, "db-guards"
    )
    with pytest.raises(sqlite3.IntegrityError, match="valid JSON"):
        connection.execute(
            "UPDATE analysis_snapshots SET parameters_json = 'NaN' WHERE id = ?",
            (snapshot.id,),
        )
    with pytest.raises(sqlite3.IntegrityError, match="fingerprint"):
        connection.execute(
            "UPDATE video_assets SET content_fingerprint = '' WHERE id = ?",
            (asset.id,),
        )
    with pytest.raises(sqlite3.IntegrityError, match="lowercase hexadecimal"):
        connection.execute(
            "UPDATE analysis_snapshots SET content_checksum = ? WHERE id = ?",
            ("A" * 64, snapshot.id),
        )


@pytest.mark.parametrize("whitespace", ["\t", "\n", "\r\n", " \t\n\r "])
def test_database_rejects_whitespace_only_fingerprints(
    connection, tmp_path, whitespace
):
    with pytest.raises(sqlite3.IntegrityError, match="fingerprint"):
        connection.execute(
            """
            INSERT INTO video_assets(
                id, original_path, display_name, created_at, updated_at,
                content_fingerprint
            ) VALUES ('whitespace-video', 'source.mp4', 'source', 'now', 'now', ?)
            """,
            (whitespace,),
        )

    asset = VideoAssetRepository(connection).create("source.mp4")
    with pytest.raises(sqlite3.IntegrityError, match="fingerprint"):
        connection.execute(
            "UPDATE video_assets SET content_fingerprint = ? WHERE id = ?",
            (whitespace, asset.id),
        )

    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(
        snapshots, tmp_path, asset.id, "whitespace-source-fingerprint"
    )
    with pytest.raises(sqlite3.IntegrityError, match="fingerprint"):
        connection.execute(
            "UPDATE analysis_snapshots SET source_fingerprint = ? WHERE id = ?",
            (whitespace, snapshot.id),
        )



def test_fail_requires_non_empty_reason_string(connection, tmp_path):
    asset = VideoAssetRepository(connection).create("source.mp4")
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(snapshots, tmp_path, asset.id, "failure-reason")
    with pytest.raises(ValueError, match="reason must be a string"):
        snapshots.fail(snapshot.id, object())
    with pytest.raises(ValueError, match="reason must not be empty"):
        snapshots.fail(snapshot.id, "  ")


def test_snapshot_parent_must_be_completed_and_same_source(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create("source.mp4")
    snapshots = AnalysisSnapshotRepository(connection)
    parent = _create_snapshot(snapshots, tmp_path, asset.id, "parent")
    child = _create_snapshot(
        snapshots, tmp_path, asset.id, "child", parent_snapshot_id=parent.id
    )

    with pytest.raises(SnapshotError, match="parent must be completed"):
        snapshots.validate(child.id)


def test_snapshot_device_is_cpu_only(connection, tmp_path):
    asset = VideoAssetRepository(connection).create("source.mp4")
    snapshot = _create_snapshot(
        AnalysisSnapshotRepository(connection), tmp_path, asset.id, "cpu"
    )

    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint"):
        connection.execute(
            "UPDATE analysis_snapshots SET device = 'GPU' WHERE id = ?",
            (snapshot.id,),
        )


def test_snapshot_replace_cannot_bypass_completed_immutability(
    connection, tmp_path
):
    asset = VideoAssetRepository(connection).create("source.mp4")
    snapshots = AnalysisSnapshotRepository(connection)
    snapshot = _create_snapshot(snapshots, tmp_path, asset.id, "immutable")
    snapshot = snapshots.complete(snapshots.validate(snapshot.id))

    with pytest.raises(sqlite3.IntegrityError, match="cannot be deleted"):
        connection.execute(
            """
            INSERT OR REPLACE INTO analysis_snapshots(
                id, video_id, schema_version, pipeline_version, created_at,
                analysis_key, parameters_json, model_versions_json, device,
                coverage_json, status, validation_state
            ) VALUES (?, ?, 'other', 'other', 'now', 'other', '{}', '{}',
                      'CPU', '{}', 'building', 'pending')
            """,
            (snapshot.id, asset.id),
        )
    assert snapshots.get(snapshot.id).content_checksum == snapshot.content_checksum


def test_external_connection_without_recursive_triggers_can_bypass_replace_guard(
    tmp_path
):
    path = tmp_path / "external.sqlite3"
    connection = connect_database(path)
    try:
        asset = VideoAssetRepository(connection).create("source.mp4")
        snapshots = AnalysisSnapshotRepository(connection)
        snapshot = _create_snapshot(snapshots, tmp_path, asset.id, "external")
        snapshot = snapshots.complete(snapshots.validate(snapshot.id))
    finally:
        connection.close()

    external = sqlite3.connect(path)
    try:
        assert external.execute("PRAGMA recursive_triggers").fetchone()[0] == 0
        external.execute(
            """
            INSERT OR REPLACE INTO analysis_snapshots(
                id, video_id, schema_version, pipeline_version, created_at,
                analysis_key, parameters_json, model_versions_json, device,
                coverage_json, status, validation_state
            ) VALUES (?, ?, 'other', 'other', 'now', 'other', '{}', '{}',
                      'CPU', '{}', 'building', 'pending')
            """,
            (snapshot.id, asset.id),
        )
        external.commit()
        assert external.execute(
            "SELECT status FROM analysis_snapshots WHERE id = ?",
            (snapshot.id,),
        ).fetchone()[0] == "building"
    finally:
        external.close()


def test_connect_database_uses_injected_path_and_creates_parent(tmp_path):
    path = tmp_path / "nested" / "library.sqlite3"
    connection = connect_database(path)
    try:
        assert path.is_file()
        assert connection.execute("SELECT COUNT(*) FROM trips").fetchone()[0] == 0
    finally:
        connection.close()
