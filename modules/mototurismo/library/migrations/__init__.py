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
from modules.mototurismo.library.migrations import v0011_moment_proposal_matches
from modules.mototurismo.library.migrations import v0012_pending_moment_proposals
from modules.mototurismo.library.migrations import v0013_moment_proposal_resolution
from modules.mototurismo.library.migrations import v0014_legacy_pending_proposals
from modules.mototurismo.library.migrations import v0015_moment_proposal_resolution_action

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
    v0011_moment_proposal_matches,
    v0012_pending_moment_proposals,
    v0013_moment_proposal_resolution,
    v0014_legacy_pending_proposals,
    v0015_moment_proposal_resolution_action,
)
