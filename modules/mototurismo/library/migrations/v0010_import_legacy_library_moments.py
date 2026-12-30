"""Import legacy editorial moments into the auditable review model."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone

VERSION = 10
NAME = "import_legacy_library_moments"

_STATEMENTS = (
    """
    CREATE TABLE legacy_moment_imports (
        legacy_moment_id TEXT PRIMARY KEY,
        moment_id TEXT NOT NULL UNIQUE
            REFERENCES moments(id) ON DELETE RESTRICT,
        source_payload_json TEXT NOT NULL CHECK (
            json_valid(source_payload_json)
            AND json_type(source_payload_json) = 'object'
        ),
        imported_at TEXT NOT NULL
    )
    """,
)


def checksum() -> str:
    payload = "\n".join(statement.strip() for statement in _STATEMENTS).encode()
    return hashlib.sha256(payload).hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validated_snapshot_id(
    connection: sqlite3.Connection, video_id: str
) -> str | None:
    row = connection.execute(
        """
        SELECT snapshot.id
        FROM analysis_snapshots AS snapshot
        LEFT JOIN video_assets AS video ON video.id = snapshot.video_id
        WHERE snapshot.video_id = ?
          AND snapshot.status = 'completed'
          AND snapshot.validation_state = 'validated'
        ORDER BY
          CASE WHEN video.active_snapshot_id = snapshot.id THEN 0 ELSE 1 END,
          COALESCE(snapshot.completed_at, snapshot.created_at) DESC,
          snapshot.id DESC
        LIMIT 1
        """,
        (video_id,),
    ).fetchone()
    return None if row is None else str(row[0])


def _review_status(legacy_status: object) -> str:
    if legacy_status in {"approved", "rejected", "pending_review"}:
        return str(legacy_status)
    # Unknown legacy states remain reviewable rather than being treated as
    # approved or rejected.
    return "pending_review"


def _import_one(connection: sqlite3.Connection, legacy: sqlite3.Row) -> None:
    payload = dict(legacy)
    legacy_id = str(payload["id"])
    existing = connection.execute(
        "SELECT moment_id FROM legacy_moment_imports WHERE legacy_moment_id = ?",
        (legacy_id,),
    ).fetchone()
    if existing is not None:
        return

    if connection.execute(
        "SELECT 1 FROM moments WHERE id = ?", (legacy_id,)
    ).fetchone() is not None:
        raise sqlite3.IntegrityError(
            f"Cannot import legacy moment {legacy_id}: moment ID already exists"
        )

    video_id = str(payload["video_id"])
    snapshot_id = _validated_snapshot_id(connection, video_id)
    if snapshot_id is None:
        raise sqlite3.IntegrityError(
            f"Cannot import legacy moment {legacy_id}: video has no completed "
            "validated analysis snapshot"
        )

    category = payload.get("category")
    title = payload.get("title")
    start = payload.get("start_seconds")
    end = payload.get("end_seconds")
    if not isinstance(category, str) or not category.strip():
        raise sqlite3.IntegrityError(
            f"Cannot import legacy moment {legacy_id}: category is empty"
        )
    if not isinstance(title, str) or not title.strip():
        raise sqlite3.IntegrityError(
            f"Cannot import legacy moment {legacy_id}: title is empty"
        )
    if (
        isinstance(start, bool) or not isinstance(start, (int, float))
        or isinstance(end, bool) or not isinstance(end, (int, float))
        or start < 0 or end <= start
    ):
        raise sqlite3.IntegrityError(
            f"Cannot import legacy moment {legacy_id}: interval is invalid"
        )

    moment_id = legacy_id
    version_id = f"legacy-import-version:{legacy_id}"
    created_at = str(payload["created_at"])
    updated_at = str(payload["updated_at"])
    status = _review_status(payload.get("status"))
    now = _utc_now()

    connection.execute(
        """
        INSERT INTO moments(
            id, video_id, current_version_id, review_status, created_at, updated_at
        ) VALUES (?, ?, NULL, ?, ?, ?)
        """,
        (moment_id, video_id, status, created_at, updated_at),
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
        ) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, 'low', ?)
        """,
        (
            version_id, moment_id, video_id, snapshot_id,
            start, end, start, end, start, end, title.strip(), title.strip(),
            created_at,
        ),
    )
    connection.execute(
        """
        UPDATE moments SET current_version_id = ?
        WHERE id = ?
        """,
        (version_id, moment_id),
    )
    connection.execute(
        """
        INSERT INTO moment_categories(moment_version_id, category, role)
        VALUES (?, ?, 'primary')
        """,
        (version_id, category.strip()),
    )
    after = {
        "review_status": status,
        "version_id": version_id,
        "legacy_import": {
            "legacy_moment_id": legacy_id,
            "origin": payload.get("origin"),
            "status": payload.get("status"),
            "description": payload.get("description"),
        },
    }
    connection.execute(
        """
        INSERT INTO moment_revision_history(
            moment_id, moment_version_id, action, before_json,
            after_json, actor, created_at
        ) VALUES (?, ?, 'created', NULL, ?, 'legacy_migration', ?)
        """,
        (
            moment_id, version_id,
            json.dumps(after, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            now,
        ),
    )
    connection.execute(
        """
        INSERT INTO legacy_moment_imports(
            legacy_moment_id, moment_id, source_payload_json, imported_at
        ) VALUES (?, ?, ?, ?)
        """,
        (
            legacy_id, moment_id,
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            now,
        ),
    )


def upgrade(connection: sqlite3.Connection) -> None:
    for statement in _STATEMENTS:
        connection.execute(statement)

    legacy_table = connection.execute(
        """
        SELECT 1 FROM sqlite_master
        WHERE type = 'table' AND name = 'library_moments'
        """
    ).fetchone()
    if legacy_table is None:
        return

    rows = connection.execute(
        "SELECT * FROM library_moments ORDER BY id"
    ).fetchall()
    for row in rows:
        _import_one(connection, row)
