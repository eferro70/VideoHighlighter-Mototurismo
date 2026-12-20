"""Versioned SQLite schema migrations."""

from modules.mototurismo.library.migrations import v0001_initial
from modules.mototurismo.library.migrations import v0002_snapshot_integrity
from modules.mototurismo.library.migrations import v0003_fingerprint_whitespace

MIGRATIONS = (v0001_initial, v0002_snapshot_integrity, v0003_fingerprint_whitespace)
