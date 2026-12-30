import json
import sqlite3

import pytest

from modules.mototurismo.library.database import connect_database
from modules.mototurismo.library.errors import MigrationError
from modules.mototurismo.library.migrations import MIGRATIONS
from modules.mototurismo.library.moment_entities import (
    Moment,
    MomentVersion,
    MomentEvidence,
    MomentCategory,
)


def _active_snapshot(connection, tmp_path):
    from modules.mototurismo.library.repositories.video_assets import VideoAssetRepository
    from modules.mototurismo.library.repositories.analysis_snapshots import AnalysisSnapshotRepository

    video = VideoAssetRepository(connection).create(
        "original.mp4",
        content_fingerprint="source-fingerprint",
        video_id="video-moments",
    )
    payload_path = tmp_path / "moments-analysis.json"
    payload_path.write_text(json.dumps({
        "snapshot_schema": "mototurismo-analysis/1",
        "snapshot_id": "snapshot-moments",
        "video_id": video.id,
        "source": {"content_fingerprint": "source-fingerprint"},
        "analysis": {
            "snapshot_id": "snapshot-moments",
            "video_id": video.id,
            "pipeline_version": "test",
            "analysis_key": "analysis-test",
        },
        "payload": {"video_metadata": {"duration": 60.0}},
    }), encoding="utf-8")
    repository = AnalysisSnapshotRepository(connection)
    snapshot = repository.create(
        video_id=video.id,
        schema_version="mototurismo-analysis/1",
        pipeline_version="test",
        analysis_key="analysis-test",
        payload_ref=payload_path,
        source_fingerprint="source-fingerprint",
        snapshot_id="snapshot-moments",
    )
    snapshot = repository.complete(repository.validate(snapshot.id))
    return video, snapshot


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
        assert tuple(latest) == (10, "import_legacy_library_moments")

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
        ).fetchone()) == (10, "import_legacy_library_moments")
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
        ).fetchone()) == (10, "import_legacy_library_moments")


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
