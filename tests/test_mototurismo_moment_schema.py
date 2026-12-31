import json
import sqlite3

import pytest

from modules.mototurismo.library.database import connect_database, migrate
from modules.mototurismo.library.errors import MigrationError
from modules.mototurismo.library.migrations import MIGRATIONS
from modules.mototurismo.library.moment_entities import (
    Moment,
    MomentVersion,
    MomentEvidence,
    MomentCategory,
)


def _active_snapshot(
    connection,
    tmp_path,
    *,
    video_id="video-moments",
    snapshot_id="snapshot-moments",
):
    from modules.mototurismo.library.repositories.video_assets import VideoAssetRepository
    from modules.mototurismo.library.repositories.analysis_snapshots import AnalysisSnapshotRepository

    video = VideoAssetRepository(connection).create(
        f"{video_id}.mp4",
        content_fingerprint=f"source-fingerprint-{video_id}",
        video_id=video_id,
    )
    payload_path = tmp_path / f"{snapshot_id}-analysis.json"
    payload_path.write_text(json.dumps({
        "snapshot_schema": "mototurismo-analysis/1",
        "snapshot_id": snapshot_id,
        "video_id": video.id,
        "source": {"content_fingerprint": f"source-fingerprint-{video_id}"},
        "analysis": {
            "snapshot_id": snapshot_id,
            "video_id": video.id,
            "pipeline_version": "test",
            "analysis_key": f"analysis-{snapshot_id}",
        },
        "payload": {"video_metadata": {"duration": 60.0}},
    }), encoding="utf-8")
    repository = AnalysisSnapshotRepository(connection)
    snapshot = repository.create(
        video_id=video.id,
        schema_version="mototurismo-analysis/1",
        pipeline_version="test",
        analysis_key=f"analysis-{snapshot_id}",
        payload_ref=payload_path,
        source_fingerprint=f"source-fingerprint-{video_id}",
        snapshot_id=snapshot_id,
    )
    snapshot = repository.complete(repository.validate(snapshot.id))
    return video, snapshot


def _additional_snapshot(connection, tmp_path, video, snapshot_id):
    from modules.mototurismo.library.repositories.analysis_snapshots import (
        AnalysisSnapshotRepository,
    )

    fingerprint = video.content_fingerprint
    payload_path = tmp_path / f"{snapshot_id}-analysis.json"
    payload_path.write_text(json.dumps({
        "snapshot_schema": "mototurismo-analysis/1",
        "snapshot_id": snapshot_id,
        "video_id": video.id,
        "source": {"content_fingerprint": fingerprint},
        "analysis": {
            "snapshot_id": snapshot_id,
            "video_id": video.id,
            "pipeline_version": "test",
            "analysis_key": f"analysis-{snapshot_id}",
        },
        "payload": {"video_metadata": {"duration": 60.0}},
    }), encoding="utf-8")
    repository = AnalysisSnapshotRepository(connection)
    snapshot = repository.create(
        video_id=video.id,
        schema_version="mototurismo-analysis/1",
        pipeline_version="test",
        analysis_key=f"analysis-{snapshot_id}",
        payload_ref=payload_path,
        source_fingerprint=fingerprint,
        snapshot_id=snapshot_id,
    )
    return repository.complete(repository.validate(snapshot.id))


def _insert_moment_and_version(connection):
    connection.execute(
        """
        INSERT INTO moments(id, video_id, review_status, created_at, updated_at)
        VALUES ('moment-1', 'video-moments', 'pending_review', 'now', 'now')
        """
    )
    connection.execute(
        """
        INSERT INTO moment_versions(
            id, moment_id, video_id, snapshot_id, version_number,
            observed_start_seconds, observed_end_seconds,
            suggested_start_seconds, suggested_end_seconds,
            current_start_seconds, current_end_seconds,
            suggested_title, current_title, detector_confidence,
            evidence_strength, confidence_band, created_at
        ) VALUES (
            'version-1', 'moment-1', 'video-moments', 'snapshot-moments', 1,
            42, 51, 42, 51, 42, 51, 'Fogo na estrada', 'Fogo na estrada',
            0.8, 0.75, 'high', 'now'
        )
        """
    )
    connection.execute(
        "UPDATE moments SET current_version_id = 'version-1' WHERE id = 'moment-1'"
    )


def test_migration_nine_is_applied_and_creates_evidence_details_schema(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        row = connection.execute(
            "SELECT version, name FROM schema_migrations WHERE version = 9"
        ).fetchone()
        assert tuple(row) == (9, "moment_evidence_details")
        tables = {
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "moments", "moment_versions", "moment_evidence",
            "moment_categories", "moment_revision_history",
        } <= tables
        evidence_columns = {
            row["name"] for row in connection.execute(
                "PRAGMA table_info(moment_evidence)"
            )
        }
        assert "details_json" in evidence_columns


def test_migration_fifteen_adds_resolution_action_preserving_existing_rows(tmp_path):
    connection = sqlite3.connect(tmp_path / "v14-upgrade.sqlite3")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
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
    try:
        for migration in MIGRATIONS[:-1]:
            migration.upgrade(connection)
            connection.execute(
                "INSERT INTO schema_migrations(version, name, checksum, applied_at) "
                "VALUES (?, ?, ?, '2026-01-01T00:00:00+00:00')",
                (migration.VERSION, migration.NAME, migration.checksum()),
            )
        connection.commit()
        video, snapshot = _active_snapshot(connection, tmp_path)
        _insert_moment_and_version(connection)
        connection.execute(
            """
            INSERT INTO pending_moment_proposals(
                snapshot_id, video_id, proposal_key, proposal_json,
                compatible_moment_ids_json, matching_status, created_at
            ) VALUES (?, ?, 'legacy-v14', '{}', '["moment-1"]', 'candidates_known', 'now')
            """,
            (snapshot.id, video.id),
        )
        connection.execute(
            """
            INSERT INTO moment_proposal_resolutions(
                snapshot_id, video_id, proposal_key, decision, moment_id, actor, resolved_at
            ) VALUES (?, ?, 'legacy-v14', 'associated', 'moment-1', 'user', 'now')
            """,
            (snapshot.id, video.id),
        )
        connection.commit()

        migrate(connection)
        assert tuple(connection.execute(
            "SELECT version, name FROM schema_migrations ORDER BY version DESC LIMIT 1"
        ).fetchone()) == (15, "moment_proposal_resolution_action")
        row = connection.execute(
            """
            SELECT decision, resolution_action, moment_id
            FROM moment_proposal_resolutions
            WHERE snapshot_id = ? AND proposal_key = 'legacy-v14'
            """,
            (snapshot.id,),
        ).fetchone()
        assert dict(row) == {
            "decision": "associated",
            "resolution_action": None,
            "moment_id": "moment-1",
        }
        # Action guard blocks inconsistent (decision, resolution_action) pairs.
        connection.execute(
            """
            INSERT INTO pending_moment_proposals(
                snapshot_id, video_id, proposal_key, proposal_json,
                compatible_moment_ids_json, matching_status, created_at
            ) VALUES (?, ?, 'guard-check', '{}', '["moment-1"]', 'candidates_known', 'now')
            """,
            (snapshot.id, video.id),
        )
        with pytest.raises(sqlite3.IntegrityError, match="resolution_action must match decision"):
            connection.execute(
                """
                INSERT INTO moment_proposal_resolutions(
                    snapshot_id, video_id, proposal_key, decision,
                    resolution_action, moment_id, actor, resolved_at
                ) VALUES (?, ?, 'guard-check', 'discarded', 'approve', NULL, 'user', 'now')
                """,
                (snapshot.id, video.id),
            )
    finally:
        connection.close()


def test_migrations_eleven_through_fourteen_are_registered_in_order():
    assert tuple(migration.VERSION for migration in MIGRATIONS) == tuple(range(1, 16))
    assert tuple(migration.NAME for migration in MIGRATIONS[-5:]) == (
        "moment_proposal_matches",
        "pending_moment_proposals",
        "moment_proposal_resolution",
        "legacy_pending_proposals",
        "moment_proposal_resolution_action",
    )




def test_migration_fourteen_upgrades_v13_schema_without_foreign_key_errors(tmp_path):
    connection = sqlite3.connect(tmp_path / "v13-upgrade.sqlite3")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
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
    try:
        for migration in MIGRATIONS[:13]:
            migration.upgrade(connection)
            connection.execute(
                """
                INSERT INTO schema_migrations(version, name, checksum, applied_at)
                VALUES (?, ?, ?, ?)
                """,
                (migration.VERSION, migration.NAME, migration.checksum(), "test"),
            )
        connection.commit()
        video, snapshot = _active_snapshot(connection, tmp_path)
        _insert_moment_and_version(connection)
        connection.execute(
            """
            INSERT INTO pending_moment_proposals(
                snapshot_id, video_id, proposal_key, proposal_json,
                compatible_moment_ids_json, created_at
            ) VALUES (?, ?, 'preserved-proposal', '{"event_type":"fire"}', '["moment-1"]', 'old')
            """,
            (snapshot.id, video.id),
        )
        connection.execute(
            """
            INSERT INTO moment_proposal_resolutions(
                snapshot_id, video_id, proposal_key, decision, moment_id,
                actor, resolved_at
            ) VALUES (?, ?, 'preserved-proposal', 'associated', 'moment-1', 'reviewer', 'old')
            """,
            (snapshot.id, video.id),
        )
        migration = MIGRATIONS[13]
        migration.upgrade(connection)
        connection.execute(
            """
            INSERT INTO schema_migrations(version, name, checksum, applied_at)
            VALUES (?, ?, ?, ?)
            """,
            (migration.VERSION, migration.NAME, migration.checksum(), "test"),
        )

        pending_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'pending_moment_proposals'"
        ).fetchone()["sql"]
        assert "matching_status" in pending_sql
        assert "historical_tolerance_missing" in pending_sql
        assert "json_array_length(compatible_moment_ids_json) = 0" in pending_sql
        preserved_pending = connection.execute(
            "SELECT proposal_key, matching_status, compatible_moment_ids_json "
            "FROM pending_moment_proposals WHERE snapshot_id = ?",
            (snapshot.id,),
        ).fetchone()
        assert tuple(preserved_pending) == (
            "preserved-proposal", "candidates_known", '["moment-1"]'
        )
        preserved_resolution = connection.execute(
            "SELECT decision, moment_id, actor, resolved_at "
            "FROM moment_proposal_resolutions WHERE snapshot_id = ?",
            (snapshot.id,),
        ).fetchone()
        assert tuple(preserved_resolution) == (
            "associated", "moment-1", "reviewer", "old"
        )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert tuple(connection.execute(
            "SELECT version, name FROM schema_migrations ORDER BY version DESC LIMIT 1"
        ).fetchone()) == (14, "legacy_pending_proposals")
        foreign_keys = connection.execute(
            "PRAGMA foreign_key_list(moment_proposal_resolutions)"
        ).fetchall()
        pairs_by_table = {}
        for row in foreign_keys:
            pairs_by_table.setdefault(row["table"], set()).add(
                (row["from"], row["to"])
            )
        assert pairs_by_table["pending_moment_proposals"] == {
            ("snapshot_id", "snapshot_id"),
            ("video_id", "video_id"),
            ("proposal_key", "proposal_key"),
        }
        assert pairs_by_table["moments"] == {
            ("moment_id", "id"), ("video_id", "video_id")
        }
    finally:
        connection.close()


def test_migration_fourteen_failure_rolls_back_all_ddl_and_copies(tmp_path):
    connection = sqlite3.connect(tmp_path / "v13-failed-upgrade.sqlite3")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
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
    try:
        for migration in MIGRATIONS[:13]:
            migration.upgrade(connection)
            connection.execute(
                """
                INSERT INTO schema_migrations(version, name, checksum, applied_at)
                VALUES (?, ?, ?, ?)
                """,
                (migration.VERSION, migration.NAME, migration.checksum(), "test"),
            )
        connection.commit()
        video, snapshot = _active_snapshot(connection, tmp_path)
        _insert_moment_and_version(connection)
        connection.execute(
            """
            INSERT INTO pending_moment_proposals(
                snapshot_id, video_id, proposal_key, proposal_json,
                compatible_moment_ids_json, created_at
            ) VALUES (?, ?, 'rollback-proposal', '{"event_type":"x"}', '["moment-1"]', 'old')
            """,
            (snapshot.id, video.id),
        )
        connection.execute(
            """
            CREATE TABLE migration_v14_failure_guard (
                snapshot_id TEXT NOT NULL,
                proposal_key TEXT NOT NULL,
                FOREIGN KEY (snapshot_id, proposal_key)
                    REFERENCES moment_proposal_resolutions(snapshot_id, proposal_key)
                    ON DELETE RESTRICT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO moment_proposal_resolutions(
                snapshot_id, video_id, proposal_key, decision, moment_id,
                actor, resolved_at
            ) VALUES (?, ?, 'rollback-proposal', 'associated', 'moment-1', 'reviewer', 'old')
            """,
            (snapshot.id, video.id),
        )
        connection.execute(
            "INSERT INTO migration_v14_failure_guard VALUES (?, 'rollback-proposal')",
            (snapshot.id,),
        )
        connection.commit()

        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY constraint failed"):
            migrate(connection)

        tables = {
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "pending_moment_proposals_v14" not in tables
        assert "moment_proposal_resolutions_v14" not in tables
        assert "pending_moment_proposals" in tables
        assert "moment_proposal_resolutions" in tables
        assert connection.execute(
            "SELECT COUNT(*) FROM pending_moment_proposals "
            "WHERE snapshot_id = ? AND proposal_key = 'rollback-proposal'",
            (snapshot.id,),
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM moment_proposal_resolutions "
            "WHERE snapshot_id = ? AND proposal_key = 'rollback-proposal'",
            (snapshot.id,),
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT MAX(version) FROM schema_migrations"
        ).fetchone()[0] == 13
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def _create_legacy_editorial_library_database(path, tmp_path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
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
    for migration in MIGRATIONS[:7]:
        migration.upgrade(connection)
        connection.execute(
            """
            INSERT INTO schema_migrations(version, name, checksum, applied_at)
            VALUES (?, ?, ?, ?)
            """,
            (migration.VERSION, migration.NAME, migration.checksum(), "legacy"),
        )
    # Repository helpers own their transactions; finish the legacy schema
    # setup before creating the video and its validated analysis snapshot.
    connection.commit()
    video, snapshot = _active_snapshot(connection, tmp_path)
    connection.execute(
        """
        CREATE TABLE library_moments (
            id TEXT PRIMARY KEY,
            video_id TEXT NOT NULL REFERENCES video_assets(id),
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            start_seconds REAL NOT NULL,
            end_seconds REAL NOT NULL,
            origin TEXT,
            status TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        INSERT INTO library_moments(
            id, video_id, category, title, description, start_seconds,
            end_seconds, origin, status, created_at, updated_at
        ) VALUES (
            'legacy-moment-1', ?, 'paisagens', 'Mirante antigo',
            'Registro legado', 12, 18, 'manual', 'approved', 'old', 'old'
        )
        """,
        (video.id,),
    )
    connection.execute(
        """
        INSERT INTO schema_migrations(version, name, checksum, applied_at)
        VALUES (8, 'editorial_library_moments',
                'fd1087aa582698b10ecf239d3f374b039ab6786197284ce0a3077e8b78cc3121',
                'legacy')
        """
    )
    connection.commit()
    connection.close()
    return video, snapshot


def test_legacy_editorial_moments_migration_is_preserved_and_extended(tmp_path):
    path = tmp_path / "legacy-library.sqlite3"
    video, snapshot = _create_legacy_editorial_library_database(path, tmp_path)

    with connect_database(path) as connection:
        legacy = connection.execute(
            """
            SELECT id, video_id, category, title, description, start_seconds,
                   end_seconds, origin, status, created_at, updated_at
            FROM library_moments WHERE id = 'legacy-moment-1'
            """
        ).fetchone()
        assert tuple(legacy) == (
            "legacy-moment-1", video.id, "paisagens", "Mirante antigo",
            "Registro legado", 12.0, 18.0, "manual", "approved", "old", "old",
        )

        legacy_migration = connection.execute(
            "SELECT name, checksum, applied_at FROM schema_migrations WHERE version = 8"
        ).fetchone()
        assert tuple(legacy_migration) == (
            "editorial_library_moments",
            "fd1087aa582698b10ecf239d3f374b039ab6786197284ce0a3077e8b78cc3121",
            "legacy",
        )

        tables = {
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "library_moments", "moments", "moment_versions",
            "moment_evidence", "moment_categories", "moment_revision_history",
        } <= tables

        latest = connection.execute(
            "SELECT version, name FROM schema_migrations ORDER BY version DESC LIMIT 1"
        ).fetchone()
        assert tuple(latest) == (15, "moment_proposal_resolution_action")

        moment = connection.execute(
            """
            SELECT id, video_id, current_version_id, review_status, created_at, updated_at
            FROM moments WHERE id = 'legacy-moment-1'
            """
        ).fetchone()
        assert tuple(moment) == (
            "legacy-moment-1", video.id, "legacy-import-version:legacy-moment-1",
            "approved", "old", "old",
        )

        version = connection.execute(
            """
            SELECT snapshot_id, version_number, observed_start_seconds,
                   observed_end_seconds, suggested_start_seconds,
                   suggested_end_seconds, current_start_seconds,
                   current_end_seconds, suggested_title, current_title,
                   detector_confidence, evidence_strength, confidence_band, created_at
            FROM moment_versions WHERE id = 'legacy-import-version:legacy-moment-1'
            """
        ).fetchone()
        assert tuple(version) == (
            snapshot.id, 1, 12.0, 18.0, 12.0, 18.0, 12.0, 18.0,
            "Mirante antigo", "Mirante antigo", None, None, "low", "old",
        )
        category = connection.execute(
            """
            SELECT category, role FROM moment_categories
            WHERE moment_version_id = 'legacy-import-version:legacy-moment-1'
            """
        ).fetchone()
        assert tuple(category) == ("paisagens", "primary")

        history = connection.execute(
            """
            SELECT action, actor, after_json FROM moment_revision_history
            WHERE moment_id = 'legacy-moment-1'
            """
        ).fetchone()
        assert history["action"] == "created"
        assert history["actor"] == "legacy_migration"
        assert json.loads(history["after_json"])["legacy_import"] == {
            "legacy_moment_id": "legacy-moment-1",
            "origin": "manual",
            "status": "approved",
            "description": "Registro legado",
        }

        imported = connection.execute(
            """
            SELECT legacy_moment_id, moment_id, source_payload_json
            FROM legacy_moment_imports WHERE legacy_moment_id = 'legacy-moment-1'
            """
        ).fetchone()
        assert imported["legacy_moment_id"] == "legacy-moment-1"
        assert imported["moment_id"] == "legacy-moment-1"
        assert json.loads(imported["source_payload_json"])["description"] == "Registro legado"

    # Reopening the database runs the migration runner again. No rows may be
    # duplicated, and the immutable first version remains the only version.
    with connect_database(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM moments").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM moment_versions").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM moment_categories").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM moment_revision_history").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM legacy_moment_imports").fetchone()[0] == 1


def test_legacy_v8_record_detects_current_schema_before_v9_is_recorded(tmp_path):
    path = tmp_path / "legacy-v8-current-schema-without-v9.sqlite3"
    video, _snapshot = _create_legacy_editorial_library_database(path, tmp_path)

    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        # The current v8 DDL was created, but the legacy v8 history row remains
        # and migration 9 has not yet been recorded.
        MIGRATIONS[7].upgrade(connection)
        connection.execute(
            """
            INSERT INTO moments(id, video_id, review_status, created_at, updated_at)
            VALUES ('current-moment-1', ?, 'pending_review', 'now', 'now')
            """,
            (video.id,),
        )
        connection.commit()
    finally:
        connection.close()

    with connect_database(path) as connection:
        assert connection.execute(
            "SELECT video_id FROM moments WHERE id = 'current-moment-1'"
        ).fetchone()[0] == video.id
        assert tuple(connection.execute(
            "SELECT version, name FROM schema_migrations ORDER BY version DESC LIMIT 1"
        ).fetchone()) == (15, "moment_proposal_resolution_action")
        assert connection.execute(
            "SELECT COUNT(*) FROM legacy_moment_imports"
        ).fetchone()[0] == 1


def test_legacy_v8_record_rejects_wrong_type_schema_name_collision(tmp_path):
    path = tmp_path / "legacy-v8-view-name-collision.sqlite3"
    _create_legacy_editorial_library_database(path, tmp_path)

    connection = sqlite3.connect(path)
    try:
        # A view named moments must not be mistaken for an absent schema.
        connection.execute("CREATE VIEW moments AS SELECT 1 AS id")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(MigrationError, match="object types: view moments"):
        connect_database(path)

    connection = sqlite3.connect(path)
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = 9"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT type FROM sqlite_master WHERE name = 'moments'"
        ).fetchone()[0] == "view"
    finally:
        connection.close()


def test_legacy_v8_record_rejects_partial_current_moment_schema(tmp_path):
    path = tmp_path / "legacy-v8-partial-current-schema.sqlite3"
    _create_legacy_editorial_library_database(path, tmp_path)

    connection = sqlite3.connect(path)
    try:
        # A name collision is not enough evidence that the whole v8 migration
        # was applied. Do not replay DDL over it or silently skip the schema.
        connection.execute("CREATE TABLE moments (id TEXT PRIMARY KEY)")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(MigrationError, match="incomplete current moment schema"):
        connect_database(path)

    connection = sqlite3.connect(path)
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = 9"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type = 'table' AND name = 'moments'"
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_legacy_v8_record_does_not_replay_existing_review_schema(tmp_path):
    path = tmp_path / "legacy-v8-with-review-schema.sqlite3"
    video, snapshot = _create_legacy_editorial_library_database(path, tmp_path)

    # Simulate the production upgrade state: the legacy v8 history row is
    # retained, while the current v8 review tables and v9 are already present.
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    MIGRATIONS[7].upgrade(connection)
    migration_nine = MIGRATIONS[8]
    connection.execute(
        """
        INSERT INTO schema_migrations(version, name, checksum, applied_at)
        VALUES (?, ?, ?, ?)
        """,
        (9, migration_nine.NAME, migration_nine.checksum(), "legacy-v9"),
    )
    connection.commit()
    connection.close()

    with connect_database(path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM library_moments"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM moments"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM moment_versions"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM legacy_moment_imports"
        ).fetchone()[0] == 1
        assert tuple(connection.execute(
            "SELECT version, name FROM schema_migrations ORDER BY version DESC LIMIT 1"
        ).fetchone()) == (15, "moment_proposal_resolution_action")


def test_moment_version_requires_completed_validated_snapshot(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        video, snapshot = _active_snapshot(connection, tmp_path)
        connection.execute(
            "INSERT INTO moments(id, video_id, created_at, updated_at) VALUES (?, ?, 'now', 'now')",
            ("moment-1", video.id),
        )
        with pytest.raises(sqlite3.IntegrityError, match="completed validated snapshot"):
            connection.execute(
                """
                INSERT INTO moment_versions(
                    id, moment_id, video_id, snapshot_id, version_number,
                    observed_start_seconds, observed_end_seconds,
                    suggested_start_seconds, suggested_end_seconds,
                    current_start_seconds, current_end_seconds,
                    suggested_title, current_title, confidence_band, created_at
                ) VALUES ('bad', 'moment-1', ?, 'missing-snapshot', 1,
                          1, 2, 1, 2, 1, 2, 'Teste', 'Teste', 'low', 'now')
                """,
                (video.id,),
            )


def test_versions_evidence_and_categories_are_immutable(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _active_snapshot(connection, tmp_path)
        _insert_moment_and_version(connection)
        connection.execute(
            """
            INSERT INTO moment_evidence(
                moment_version_id, snapshot_id, event_type, source,
                timestamp_seconds, state, confidence
            ) VALUES ('version-1', 'snapshot-moments', 'fire', 'object_detector', 43, 'present', 0.9)
            """
        )
        connection.execute(
            "INSERT INTO moment_categories(moment_version_id, category, role) VALUES ('version-1', 'incidentes', 'primary')"
        )
        with pytest.raises(sqlite3.IntegrityError, match="moment versions are immutable"):
            connection.execute(
                "UPDATE moment_versions SET current_title = 'Alterado' WHERE id = 'version-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="moment evidence is immutable"):
            connection.execute(
                "UPDATE moment_evidence SET state = 'unknown' WHERE moment_version_id = 'version-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="moment version categories cannot be deleted"):
            connection.execute(
                "DELETE FROM moment_categories WHERE moment_version_id = 'version-1'"
            )


def test_one_primary_category_per_version(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _active_snapshot(connection, tmp_path)
        _insert_moment_and_version(connection)
        connection.execute(
            "INSERT INTO moment_categories(moment_version_id, category, role) VALUES ('version-1', 'incidentes', 'primary')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO moment_categories(moment_version_id, category, role) VALUES ('version-1', 'fogo', 'primary')"
            )
        connection.execute(
            "INSERT INTO moment_categories(moment_version_id, category, role) VALUES ('version-1', 'paisagens', 'secondary')"
        )



def test_snapshot_moment_proposal_integrity_constraints(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        video, snapshot = _active_snapshot(connection, tmp_path)
        other_video, other_snapshot = _active_snapshot(
            connection,
            tmp_path,
            video_id="video-other",
            snapshot_id="snapshot-other",
        )
        _insert_moment_and_version(connection)
        connection.execute(
            """
            INSERT INTO moments(id, video_id, review_status, created_at, updated_at)
            VALUES ('moment-unlisted', ?, 'pending_review', 'now', 'now')
            """,
            (video.id,),
        )
        connection.execute(
            """
            INSERT INTO moment_versions(
                id, moment_id, video_id, snapshot_id, version_number,
                observed_start_seconds, observed_end_seconds,
                suggested_start_seconds, suggested_end_seconds,
                current_start_seconds, current_end_seconds,
                suggested_title, current_title, confidence_band, created_at
            ) VALUES (
                'version-unlisted', 'moment-unlisted', ?, ?, 1,
                20, 24, 20, 24, 20, 24, 'Unlisted', 'Unlisted', 'low', 'now'
            )
            """,
            (video.id, snapshot.id),
        )
        connection.execute(
            "UPDATE moments SET current_version_id = 'version-unlisted' "
            "WHERE id = 'moment-unlisted'"
        )
        connection.execute(
            """
            INSERT INTO moments(id, video_id, review_status, created_at, updated_at)
            VALUES ('moment-other', ?, 'pending_review', 'now', 'now')
            """,
            (other_video.id,),
        )
        connection.execute(
            """
            INSERT INTO moment_versions(
                id, moment_id, video_id, snapshot_id, version_number,
                observed_start_seconds, observed_end_seconds,
                suggested_start_seconds, suggested_end_seconds,
                current_start_seconds, current_end_seconds,
                suggested_title, current_title, confidence_band, created_at
            ) VALUES (
                'version-other', 'moment-other', ?, ?, 1,
                1, 2, 1, 2, 1, 2, 'Other', 'Other', 'low', 'now'
            )
            """,
            (other_video.id, other_snapshot.id),
        )
        connection.execute(
            "UPDATE moments SET current_version_id = 'version-other' "
            "WHERE id = 'moment-other'"
        )
        same_video_other_snapshot = _additional_snapshot(
            connection, tmp_path, video, "snapshot-same-video-other"
        )

        association = (
            snapshot.id, video.id, "proposal-key-1", "moment-1", "now"
        )
        connection.execute(
            """
            INSERT INTO moment_proposal_matches(
                snapshot_id, video_id, proposal_key, moment_id, matched_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            association,
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO moment_proposal_matches(
                    snapshot_id, video_id, proposal_key, moment_id, matched_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (*association[:2], "proposal-key-1", "moment-1", "later"),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO moment_proposal_matches(
                    snapshot_id, video_id, proposal_key, moment_id, matched_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (snapshot.id, video.id, "proposal-key-2", "moment-1", "later"),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO moment_proposal_matches(
                    snapshot_id, video_id, proposal_key, moment_id, matched_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    snapshot.id, other_video.id, "wrong-snapshot-video",
                    "moment-1", "later",
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO moment_proposal_matches(
                    snapshot_id, video_id, proposal_key, moment_id, matched_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    snapshot.id, video.id, "wrong-moment-video",
                    "moment-other", "later",
                ),
            )
        with pytest.raises(sqlite3.IntegrityError, match="version from its snapshot"):
            connection.execute(
                """
                INSERT INTO moment_proposal_matches(
                    snapshot_id, video_id, proposal_key, moment_id, matched_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    same_video_other_snapshot.id, video.id,
                    "wrong-version-snapshot", "moment-1", "later",
                ),
            )

        connection.execute(
            """
            INSERT INTO pending_moment_proposals(
                snapshot_id, video_id, proposal_key, proposal_json,
                compatible_moment_ids_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot.id, video.id, "pending-key", '{"event_type":"x"}',
                '["moment-1"]', "now",
            ),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO pending_moment_proposals(
                    snapshot_id, video_id, proposal_key, proposal_json,
                    compatible_moment_ids_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot.id, video.id, "pending-key", '{"event_type":"y"}',
                    '["moment-1"]', "later",
                ),
            )
        with pytest.raises(sqlite3.IntegrityError, match="pending moment proposals are immutable"):
            connection.execute(
                "UPDATE pending_moment_proposals SET proposal_json = '{}' "
                "WHERE snapshot_id = ? AND proposal_key = 'pending-key'",
                (snapshot.id,),
            )
        with pytest.raises(
            sqlite3.IntegrityError,
            match="pending proposal candidates must belong to its video",
        ):
            connection.execute(
                """
                INSERT INTO pending_moment_proposals(
                    snapshot_id, video_id, proposal_key, proposal_json,
                    compatible_moment_ids_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot.id, video.id, "wrong-video-candidate",
                    '{"event_type":"x"}', '["moment-other"]', "later",
                ),
            )
        with pytest.raises(sqlite3.IntegrityError, match="pending moment proposals are immutable"):
            connection.execute(
                "DELETE FROM pending_moment_proposals "
                "WHERE snapshot_id = ? AND proposal_key = 'pending-key'",
                (snapshot.id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="moment proposal matches are immutable"):
            connection.execute(
                "UPDATE moment_proposal_matches SET proposal_key = 'changed' "
                "WHERE snapshot_id = ? AND proposal_key = 'proposal-key-1'",
                (snapshot.id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="moment proposal matches are immutable"):
            connection.execute(
                "DELETE FROM moment_proposal_matches "
                "WHERE snapshot_id = ? AND proposal_key = 'proposal-key-1'",
                (snapshot.id,),
            )

        resolution = (
            snapshot.id, video.id, "pending-key", "associated",
            "moment-1", "reviewer", "now",
        )
        connection.execute(
            """
            INSERT INTO moment_proposal_resolutions(
                snapshot_id, video_id, proposal_key, decision, moment_id,
                actor, resolved_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            resolution,
        )
        with pytest.raises(
            sqlite3.IntegrityError,
            match="resolved moment must be one of the recorded candidates",
        ):
            connection.execute(
                """
                INSERT INTO moment_proposal_resolutions(
                    snapshot_id, video_id, proposal_key, decision, moment_id,
                    actor, resolved_at
                ) VALUES (?, ?, 'pending-key', 'associated', 'moment-unlisted', 'reviewer', 'later')
                """,
                (snapshot.id, video.id),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO moment_proposal_resolutions(
                    snapshot_id, video_id, proposal_key, decision, moment_id,
                    actor, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                resolution,
            )
        connection.execute(
            """
            INSERT INTO pending_moment_proposals(
                snapshot_id, video_id, proposal_key, proposal_json,
                compatible_moment_ids_json, matching_status, created_at
            ) VALUES (?, ?, 'legacy-empty-key', '{"event_type":"x"}', '[]',
                      'historical_tolerance_missing', 'now')
            """,
            (snapshot.id, video.id),
        )
        connection.execute(
            """
            INSERT INTO moment_proposal_resolutions(
                snapshot_id, video_id, proposal_key, decision, moment_id,
                actor, resolved_at
            ) VALUES (?, ?, 'legacy-empty-key', 'associated', 'moment-1', 'reviewer', 'now')
            """,
            (snapshot.id, video.id),
        )
        with pytest.raises(sqlite3.IntegrityError, match="source snapshot"):
            connection.execute(
                """
                INSERT INTO moment_proposal_resolutions(
                    snapshot_id, video_id, proposal_key, decision, moment_id,
                    actor, resolved_at
                ) VALUES (?, ?, 'legacy-empty-key', 'associated', 'moment-other', 'reviewer', 'later')
                """,
                (snapshot.id, video.id),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO moment_proposal_resolutions(
                    snapshot_id, video_id, proposal_key, decision, moment_id,
                    actor, resolved_at
                ) VALUES (?, ?, 'legacy-empty-key', 'discarded', NULL, 'reviewer', 'later')
                """,
                (snapshot.id, other_video.id),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO moment_proposal_resolutions(
                    snapshot_id, video_id, proposal_key, decision, moment_id,
                    actor, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot.id, video.id, "pending-key", "associated",
                    "moment-other", "reviewer", "later",
                ),
            )
        with pytest.raises(sqlite3.IntegrityError, match="moment proposal resolutions are immutable"):
            connection.execute(
                "UPDATE moment_proposal_resolutions SET actor = 'changed' "
                "WHERE snapshot_id = ? AND proposal_key = 'pending-key'",
                (snapshot.id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="moment proposal resolutions are immutable"):
            connection.execute(
                "DELETE FROM moment_proposal_resolutions "
                "WHERE snapshot_id = ? AND proposal_key = 'pending-key'",
                (snapshot.id,),
            )

        assert other_snapshot.video_id == other_video.id


def test_rejected_moment_identity_is_independent_of_new_versions(tmp_path):
    with connect_database(tmp_path / "library.sqlite3") as connection:
        _active_snapshot(connection, tmp_path)
        _insert_moment_and_version(connection)
        connection.execute(
            "UPDATE moments SET review_status = 'rejected', updated_at = 'later' WHERE id = 'moment-1'"
        )
        connection.execute(
            """
            INSERT INTO moment_revision_history(
                moment_id, moment_version_id, action, after_json, actor, created_at
            ) VALUES (
                'moment-1', 'version-1', 'rejected',
                '{"review_status":"rejected"}', 'user', 'later'
            )
            """
        )
        assert connection.execute(
            "SELECT review_status FROM moments WHERE id = 'moment-1'"
        ).fetchone()[0] == "rejected"
        assert connection.execute(
            "SELECT COUNT(*) FROM moment_revision_history WHERE moment_id = 'moment-1'"
        ).fetchone()[0] == 1


def test_moment_entities_validate_intervals_and_confidence():
    with pytest.raises(ValueError, match="observed interval"):
        MomentVersion(
            id="v", moment_id="m", video_id="video", snapshot_id="snapshot",
            version_number=1, observed_start_seconds=5, observed_end_seconds=5,
            suggested_start_seconds=4, suggested_end_seconds=6,
            current_start_seconds=4, current_end_seconds=6,
            suggested_title="Momento", current_title="Momento",
            detector_confidence=None, evidence_strength=None,
            confidence_band="low", created_at="now",
        )
    with pytest.raises(ValueError, match="between 0 and 1"):
        MomentEvidence(
            id=1, moment_version_id="v", snapshot_id="s",
            event_type="fire", source="detector", timestamp_seconds=1,
            state="present", confidence=1.5,
        )
    assert Moment(
        id="m", video_id="video", current_version_id=None,
        review_status="pending_review", created_at="now", updated_at="now",
    ).review_status == "pending_review"
    assert MomentCategory(
        id=1, moment_version_id="v", category="paisagens", role="secondary"
    ).role == "secondary"
