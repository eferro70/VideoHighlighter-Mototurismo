"""Errors raised by the Mototurismo data library."""


class LibraryError(Exception):
    """Base error for library operations."""


class MigrationError(LibraryError):
    """The database schema could not be migrated safely."""


class SnapshotError(LibraryError):
    """A snapshot failed validation or a lifecycle constraint."""
