"""Versioned SQLite schema migrations."""

from modules.mototurismo.library.migrations import v0001_initial
from modules.mototurismo.library.migrations import v0002_snapshot_integrity
from modules.mototurismo.library.migrations import v0003_fingerprint_whitespace
from modules.mototurismo.library.migrations import v0004_temporal_scope
from modules.mototurismo.library.migrations import v0005_temporal_scope_v2

MIGRATIONS = (
    v0001_initial,
    v0002_snapshot_integrity,
    v0003_fingerprint_whitespace,
    v0004_temporal_scope,
    v0005_temporal_scope_v2,
)
