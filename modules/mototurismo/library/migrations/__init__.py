"""Versioned SQLite schema migrations."""

from modules.mototurismo.library.migrations import v0001_initial
from modules.mototurismo.library.migrations import v0002_snapshot_integrity
from modules.mototurismo.library.migrations import v0003_fingerprint_whitespace
from modules.mototurismo.library.migrations import v0004_temporal_scope
from modules.mototurismo.library.migrations import v0005_temporal_scope_v2
from modules.mototurismo.library.migrations import v0006_coverage_evidence
from modules.mototurismo.library.migrations import v0007_snapshot_coverage
from modules.mototurismo.library.migrations import v0008_moment_candidates
from modules.mototurismo.library.migrations import v0009_moment_evidence_details
from modules.mototurismo.library.migrations import v0010_import_legacy_library_moments

MIGRATIONS = (
    v0001_initial,
    v0002_snapshot_integrity,
    v0003_fingerprint_whitespace,
    v0004_temporal_scope,
    v0005_temporal_scope_v2,
    v0006_coverage_evidence,
    v0007_snapshot_coverage,
    v0008_moment_candidates,
    v0009_moment_evidence_details,
    v0010_import_legacy_library_moments,
)
