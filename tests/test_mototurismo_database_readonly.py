import sqlite3

import pytest

from modules.mototurismo.library.database import (
    connect_database,
    connect_database_readonly,
)


def _create_database(path):
    connection = connect_database(path)
    connection.execute(
        "CREATE TABLE readonly_test (id INTEGER PRIMARY KEY, value TEXT)"
    )
    connection.execute(
        "INSERT INTO readonly_test(value) VALUES (?)", ("original",)
    )
    connection.close()


def test_readonly_connection_allows_select_and_sets_pragmas(tmp_path):
    path = tmp_path / "library.sqlite3"
    _create_database(path)

    connection = connect_database_readonly(path)
    try:
        row = connection.execute(
            "SELECT value FROM readonly_test"
        ).fetchone()

        assert row["value"] == "original"
        assert connection.execute("PRAGMA query_only").fetchone()[0] == 1
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        connection.close()


def test_readonly_connection_rejects_writes(tmp_path):
    path = tmp_path / "library.sqlite3"
    _create_database(path)

    connection = connect_database_readonly(path)
    try:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute(
                "INSERT INTO readonly_test(value) VALUES (?)", ("alterado",)
            )
    finally:
        connection.close()

    check = connect_database_readonly(path)
    try:
        count = check.execute(
            "SELECT COUNT(*) FROM readonly_test"
        ).fetchone()[0]
        assert count == 1
    finally:
        check.close()


def test_readonly_connection_does_not_create_missing_database(tmp_path):
    path = tmp_path / "missing" / "library.sqlite3"

    with pytest.raises(sqlite3.OperationalError):
        connect_database_readonly(path)

    assert not path.exists()
    assert not path.parent.exists()


def test_readonly_connection_does_not_change_migration_history(tmp_path):
    path = tmp_path / "library.sqlite3"
    _create_database(path)

    writable = connect_database(path)
    before = writable.execute(
        "SELECT version, name, checksum, applied_at "
        "FROM schema_migrations ORDER BY version"
    ).fetchall()
    writable.close()

    readonly = connect_database_readonly(path)
    try:
        after = readonly.execute(
            "SELECT version, name, checksum, applied_at "
            "FROM schema_migrations ORDER BY version"
        ).fetchall()
        assert [tuple(row) for row in after] == [
            tuple(row) for row in before
        ]
    finally:
        readonly.close()


@pytest.mark.parametrize("timeout", [-1, float("inf"), float("nan"), True])
def test_readonly_connection_rejects_invalid_timeout(tmp_path, timeout):
    path = tmp_path / "library.sqlite3"
    _create_database(path)

    with pytest.raises(ValueError):
        connect_database_readonly(path, timeout=timeout)
