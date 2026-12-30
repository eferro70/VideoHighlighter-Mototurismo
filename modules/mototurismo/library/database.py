"""SQLite connection setup and transactional migration runner."""

from __future__ import annotations

import math
import numbers
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from typing import Iterator

from modules.mototurismo.library.errors import MigrationError
from modules.mototurismo.library.migrations import MIGRATIONS
from modules.mototurismo.library.paths import database_path


# Exact signature of the legacy v8 migration that created library_moments.
# Its table is retained; the current v8 schema is layered alongside it.
_LEGACY_EDITORIAL_MOMENTS_MIGRATION = (
    "editorial_library_moments",
    "fd1087aa582698b10ecf239d3f374b039ab6786197284ce0a3077e8b78cc3121",
)



# Objects created together by the current v8 migration. Migrations run in one
# transaction, so a complete set identifies an already-applied schema even
# when a legacy database still has the old v8 history row.
_CURRENT_V8_MOMENT_SCHEMA_OBJECTS = frozenset({
    ("table", "moments"),
    ("table", "moment_versions"),
    ("table", "moment_evidence"),
    ("table", "moment_categories"),
    ("table", "moment_revision_history"),
    ("index", "idx_moment_categories_one_primary"),
    ("index", "idx_moments_video_status"),
    ("index", "idx_moment_versions_moment"),
    ("index", "idx_moment_evidence_version"),
    ("index", "idx_moment_revision_history_moment"),
    ("trigger", "moment_versions_snapshot_guard"),
    ("trigger", "moment_versions_immutable_update"),
    ("trigger", "moment_versions_immutable_delete"),
    ("trigger", "moment_evidence_immutable_update"),
    ("trigger", "moment_evidence_immutable_delete"),
    ("trigger", "moment_categories_immutable_update"),
    ("trigger", "moment_categories_immutable_delete"),
    ("trigger", "moment_revision_history_immutable_update"),
    ("trigger", "moment_revision_history_immutable_delete"),
})


def _current_moment_schema_state(connection: sqlite3.Connection) -> str:
    """Return absent/complete, rejecting a partial or conflicting v8 schema."""
    expected_types = {
        name: kind for kind, name in _CURRENT_V8_MOMENT_SCHEMA_OBJECTS
    }
    existing_types = {
        row["name"]: row["type"]
        for row in connection.execute(
            "SELECT type, name FROM sqlite_master"
        )
        if row["name"] in expected_types
    }
    conflicts = sorted(
        (name, expected, existing_types[name])
        for name, expected in expected_types.items()
        if name in existing_types and existing_types[name] != expected
    )
    if conflicts:
        description = ", ".join(
            f"{actual} {name} (expected {expected})"
            for name, expected, actual in conflicts
        )
        raise MigrationError(
            "Legacy v8 history conflicts with current moment schema "
            f"object types: {description}"
        )

    present = {
        (kind, name)
        for name, kind in expected_types.items()
        if existing_types.get(name) == kind
    }
    if not present:
        return "absent"
    missing = sorted(_CURRENT_V8_MOMENT_SCHEMA_OBJECTS - present)
    if missing:
        description = ", ".join(f"{kind} {name}" for kind, name in missing)
        raise MigrationError(
            "Legacy v8 history conflicts with an incomplete current moment "
            f"schema; missing objects: {description}"
        )
    return "complete"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def transaction(
    connection: sqlite3.Connection, mode: str = "IMMEDIATE"
) -> Iterator[sqlite3.Connection]:
    """Run a top-level transaction; nested transactions are not supported."""
    if mode not in {"DEFERRED", "IMMEDIATE", "EXCLUSIVE"}:
        raise ValueError(f"Unsupported transaction mode: {mode}")
    if connection.in_transaction:
        raise sqlite3.ProgrammingError("Nested transactions are not supported")
    connection.execute(f"BEGIN {mode}")
    try:
        yield connection
    except BaseException:
        try:
            connection.rollback()
        except BaseException:
            pass
        raise
    else:
        try:
            connection.commit()
        except BaseException:
            try:
                connection.rollback()
            except BaseException:
                pass
            raise


def migrate(connection: sqlite3.Connection) -> None:
    """Validate migration history and apply pending migrations atomically."""
    with transaction(connection, "EXCLUSIVE"):
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                checksum TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )

        applied = {
            row["version"]: (row["name"], row["checksum"])
            for row in connection.execute(
                "SELECT version, name, checksum FROM schema_migrations"
            )
        }
        known_versions = {migration.VERSION for migration in MIGRATIONS}
        expected_versions = [migration.VERSION for migration in MIGRATIONS]
        versions = sorted(applied)

        if versions != expected_versions[:len(versions)]:
            raise MigrationError("Database migration history is not contiguous")

        unknown = set(applied) - known_versions
        if unknown:
            raise MigrationError(
                f"Database contains unknown migration versions: {sorted(unknown)}"
            )

        for migration in MIGRATIONS:
            expected = (migration.NAME, migration.checksum())
            if migration.VERSION in applied:
                recorded = applied[migration.VERSION]
                if recorded == expected:
                    continue
                if (
                    migration.VERSION == 8
                    and recorded == _LEGACY_EDITORIAL_MOMENTS_MIGRATION
                ):
                    # The legacy editorial schema used v8 for library_moments.
                    # A later migration record is not a reliable marker for the
                    # current v8 schema: v8 may have been created before v9 was
                    # recorded. Inspect the complete schema before deciding
                    # whether to apply or skip this non-idempotent migration.
                    schema_state = _current_moment_schema_state(connection)
                    if schema_state == "absent":
                        if 9 in applied:
                            raise MigrationError(
                                "Migration 9 is recorded but the current v8 "
                                "moment schema is missing"
                            )
                        migration.upgrade(connection)
                    continue
                raise MigrationError(
                    f"Applied migration {migration.VERSION} does not match "
                    "the migration source"
                )

            migration.upgrade(connection)
            connection.execute(
                """
                INSERT INTO schema_migrations(version, name, checksum, applied_at)
                VALUES (?, ?, ?, ?)
                """,
                (migration.VERSION, migration.NAME, expected[1], utc_now()),
            )


def connect_database(
    path: str | os.PathLike[str] | None = None, *, timeout: float = 5.0
) -> sqlite3.Connection:
    """Open and migrate a library database at a durable per-user path.

    ``path`` is injectable for tests. The default is platform data storage,
    never the project root or current working directory.
    """
    if isinstance(timeout, bool) or not isinstance(timeout, (numbers.Real, Decimal)):
        raise ValueError("timeout must be a finite, non-negative number")
    try:
        timeout_seconds = float(timeout)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(
            "timeout must be a finite, non-negative number"
        ) from exc
    if not math.isfinite(timeout_seconds) or timeout_seconds < 0:
        raise ValueError("timeout must be a finite, non-negative number")

    target = database_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(
        str(target),
        timeout=timeout_seconds,
        isolation_level=None,
    )
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA recursive_triggers = ON")
        connection.execute(
            f"PRAGMA busy_timeout = {int(timeout_seconds * 1000)}"
        )
        if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise RuntimeError("SQLite foreign key enforcement is unavailable")
        migrate(connection)
    except BaseException:
        connection.close()
        raise
    return connection


def connect_database_readonly(
    path: str | os.PathLike[str] | None = None, *, timeout: float = 5.0
) -> sqlite3.Connection:
    """Open an existing library database without allowing writes or migrations."""
    if isinstance(timeout, bool) or not isinstance(timeout, (numbers.Real, Decimal)):
        raise ValueError("timeout must be a finite, non-negative number")
    try:
        timeout_seconds = float(timeout)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(
            "timeout must be a finite, non-negative number"
        ) from exc
    if not math.isfinite(timeout_seconds) or timeout_seconds < 0:
        raise ValueError("timeout must be a finite, non-negative number")

    target = database_path(path)
    connection = sqlite3.connect(
        f"{target.as_uri()}?mode=ro",
        uri=True,
        timeout=timeout_seconds,
        isolation_level=None,
    )
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA query_only = ON")
        connection.execute(
            f"PRAGMA busy_timeout = {int(timeout_seconds * 1000)}"
        )
        if connection.execute("PRAGMA query_only").fetchone()[0] != 1:
            raise RuntimeError("SQLite query-only mode is unavailable")
        if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise RuntimeError("SQLite foreign key enforcement is unavailable")
    except BaseException:
        connection.close()
        raise
    return connection
