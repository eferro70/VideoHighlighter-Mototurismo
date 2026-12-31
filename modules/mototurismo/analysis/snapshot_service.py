"""Persist legacy VideoHighlighter analysis caches as immutable snapshots."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from modules.media.video_cache import holds_analysis
from modules.mototurismo.analysis.cache_adapter import (
    SNAPSHOT_SCHEMA,
    adapt_cache_data,
)
from modules.mototurismo.analysis.coverage_scope import build_temporal_scope
from modules.mototurismo.library.database import utc_now
from modules.mototurismo.library.repositories.coverage_evidence import (
    CoverageEvidenceRepository,
)
from modules.mototurismo.library.temporal_scope import TemporalInterval
from modules.mototurismo.library.repositories.analysis_snapshots import (
    AnalysisSnapshotRepository,
)
from modules.mototurismo.library.repositories.video_assets import (
    VideoAssetRepository,
)
from modules.mototurismo.moments.category_map import EVENT_CATEGORY_MAP

_BLOCK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class SnapshotResult:
    video_id: str
    snapshot_id: str
    source_fingerprint: str
    payload_path: str
    reused_video_asset: bool
    previous_fingerprint: str | None
    generated_moment_count: int = 0
    existing_moment_count: int = 0
    withheld_moments: tuple[tuple[str, str, str], ...] = ()
    moment_generation_error: str | None = None


def _fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(_BLOCK_SIZE), b""):
            digest.update(block)
    return f"sha256:{digest.hexdigest()}"


def _normalise_path(path: str | os.PathLike[str]) -> Path:
    result = Path(path).expanduser().resolve()
    if not result.is_file():
        raise FileNotFoundError(f"Video file not found: {result}")
    return result


def _write_json_atomic(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(
        data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")

    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(encoded)
            temporary.flush()
            os.fsync(temporary.fileno())

        os.replace(temporary_path, path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _find_asset_by_path(connection, original_path: str):
    row = connection.execute(
        """
        SELECT id
        FROM video_assets
        WHERE original_path = ?
        ORDER BY created_at, id
        LIMIT 1
        """,
        (original_path,),
    ).fetchone()
    return row["id"] if row else None


def _update_asset_file_metadata(connection, video_id: str, stat) -> None:
    connection.execute(
        """
        UPDATE video_assets
        SET file_size = ?,
            mtime_ns = ?,
            updated_at = ?
        WHERE id = ?
        """,
        (stat.st_size, stat.st_mtime_ns, utc_now(), video_id),
    )


def persist_cached_analysis(
    connection,
    cache,
    video_path: str | os.PathLike[str],
    *,
    payload_dir: str | os.PathLike[str],
    cache_params: Mapping[str, Any] | None = None,
    trip_id: str | None = None,
    required_coverage: Sequence[str] = (),
    model_versions: Mapping[str, Any] | None = None,
    video_metadata: Mapping[str, Any] | None = None,
    coverage_run_id: str | None = None,
    coverage_stream_metadata: Mapping[str, Mapping[str, Any]] | None = None,
    category_map: Mapping[str, str | Sequence[str]] | None = None,
) -> SnapshotResult:
    """Persist an existing compatible cache without running the video pipeline."""
    path = _normalise_path(video_path)
    original_path = str(path)
    fingerprint = _fingerprint(path)
    stat = path.stat()

    assets = VideoAssetRepository(connection)
    snapshots = AnalysisSnapshotRepository(connection)

    # Invalidate an existing snapshot before attempting to load the cache.
    existing_id = _find_asset_by_path(connection, original_path)
    reused = existing_id is not None
    previous_fingerprint = None

    if existing_id is not None:
        asset = assets.get(existing_id)
        if asset is None:
            raise RuntimeError("Existing video asset could not be loaded")

        previous_fingerprint = asset.content_fingerprint

        if previous_fingerprint != fingerprint:
            asset = assets.relink(
                asset.id,
                original_path,
                content_fingerprint=fingerprint,
            )

        _update_asset_file_metadata(connection, asset.id, stat)
    else:
        asset = None

    # A missing cache must not leave an old snapshot active.
    cache_data = cache.load(original_path, params=cache_params)
    if cache_data is None:
        raise ValueError("No compatible analysis cache exists for this video")

    if not isinstance(cache_data, Mapping) or not holds_analysis(cache_data):
        raise ValueError("Cache does not contain a complete analysis")

    pipeline_version = cache_data.get("pipeline_version")
    if not isinstance(pipeline_version, str) or not pipeline_version.strip():
        raise ValueError("Cache is missing a valid pipeline_version")

    # Do not register a new video until a usable analysis cache exists.
    if asset is None:
        metadata = dict(video_metadata or {})
        asset = assets.create(
            original_path,
            trip_id=trip_id,
            duration=metadata.get("duration"),
            fps=metadata.get("fps"),
            width=metadata.get("width"),
            height=metadata.get("height"),
            file_size=stat.st_size,
            mtime_ns=stat.st_mtime_ns,
            content_fingerprint=fingerprint,
        )

    snapshot_id = str(uuid.uuid4())
    payload_path = (
        Path(payload_dir).expanduser().resolve()
        / asset.id
        / f"{snapshot_id}.json"
    )

    adapted = adapt_cache_data(
        cache_data,
        video_id=asset.id,
        snapshot_id=snapshot_id,
        source_fingerprint=fingerprint,
    )

    coverage = adapted["coverage"]

    partial_categories = [
        category
        for category, state in coverage.items()
        if state == "partial"
    ]
    if partial_categories:
        names = ", ".join(sorted(partial_categories))
        raise ValueError(
            f"Partial analysis coverage is not accepted: {names}"
        )

    analysis = adapted["envelope"]["analysis"]

    parameters = cache_data.get("analysis_parameters")
    if not isinstance(parameters, Mapping):
        parameters = {}

    analysis_key = analysis.get("analysis_key") or "legacy-cache"
    coverage_result = None
    temporal_scope = None
    if coverage_run_id is not None:
        if not isinstance(coverage_run_id, str) or not coverage_run_id.strip():
            raise ValueError("coverage_run_id must be a non-empty string")
        metadata = video_metadata
        if metadata is None:
            cached_metadata = cache_data.get("video_metadata")
            metadata = cached_metadata if isinstance(cached_metadata, Mapping) else {}
        duration = metadata.get("duration") if isinstance(metadata, Mapping) else None
        requested = None
        if (
            isinstance(duration, (int, float))
            and not isinstance(duration, bool)
            and duration > 0
        ):
            requested = TemporalInterval(0.0, float(duration))

        evidence_repository = CoverageEvidenceRepository(connection)
        coverage_result = evidence_repository.build(
            coverage_run_id.strip(), original_path, requested=requested
        )
        if not coverage_result.evidence:
            raise ValueError(
                f"Coverage run {coverage_run_id!r} has no evidence for this video"
            )

        if coverage_stream_metadata is not None:
            if requested is None or duration is None:
                raise ValueError(
                    "video duration is required to build a TemporalScope"
                )
            temporal_scope = build_temporal_scope(
                coverage_result,
                source_duration_seconds=float(duration),
                requested=requested,
                stream_metadata=coverage_stream_metadata,
            )
    elif coverage_stream_metadata is not None:
        raise ValueError("coverage_stream_metadata requires coverage_run_id")

    snapshot_created = False

    try:
        _write_json_atomic(payload_path, adapted["envelope"])

        snapshot = snapshots.create(
            video_id=asset.id,
            schema_version=SNAPSHOT_SCHEMA,
            pipeline_version=pipeline_version,
            analysis_key=analysis_key,
            payload_ref=str(payload_path),
            parameters=parameters,
            model_versions=model_versions or {},
            coverage=coverage,
            source_fingerprint=fingerprint,
            snapshot_id=snapshot_id,
            temporal_scope=temporal_scope,
            coverage_run_id=coverage_run_id.strip() if coverage_run_id else None,
            coverage_result=coverage_result,
        )
        snapshot_created = True

        validation = snapshots.validate(
            snapshot.id,
            required_coverage=required_coverage,
        )

        # Recheck the source before completing and activating the snapshot.
        if _fingerprint(path) != fingerprint:
            raise ValueError(
                "Video content changed while its analysis was being persisted"
            )

        snapshots.complete(validation)

        if _fingerprint(path) != fingerprint:
            raise ValueError(
                "Video content changed before snapshot activation"
            )

        snapshots.activate(
            asset.id,
            snapshot.id,
            required_coverage=required_coverage,
        )

    except Exception as exc:
        if snapshot_created:
            try:
                snapshots.fail(snapshot_id, str(exc)[:2000])
            except Exception:
                pass
        raise

    generated_moment_count = 0
    existing_moment_count = 0
    withheld_moments: tuple[tuple[str, str, str], ...] = ()
    moment_generation_error = None
    try:
        from modules.mototurismo.moments.service import MomentService

        generation = MomentService(connection).generate_from_snapshot(
            snapshot.id,
            category_map=(
                EVENT_CATEGORY_MAP if category_map is None else category_map
            ),
        )
        generated_moment_count = len(generation.created_moments)
        existing_moment_count = len(generation.existing_moment_ids)
        withheld_moments = generation.generation.withheld
        print(
            f"Moment generation for snapshot {snapshot.id}: "
            f"{generated_moment_count} created, "
            f"{existing_moment_count} already present, "
            f"{len(withheld_moments)} withheld."
        )
    except Exception as exc:
        moment_generation_error = f"{type(exc).__name__}: {exc}"
        print(
            f"Moment generation failed for persisted snapshot {snapshot.id}: "
            f"{moment_generation_error}"
        )

    return SnapshotResult(
        video_id=asset.id,
        snapshot_id=snapshot_id,
        source_fingerprint=fingerprint,
        payload_path=str(payload_path),
        reused_video_asset=reused,
        previous_fingerprint=previous_fingerprint,
        generated_moment_count=generated_moment_count,
        existing_moment_count=existing_moment_count,
        withheld_moments=withheld_moments,
        moment_generation_error=moment_generation_error,
    )


class _InMemoryAnalysisCache:
    """Minimal cache adapter for analysis already delivered by the pipeline."""

    def __init__(self, analysis_data: Mapping[str, Any]):
        self.analysis_data = analysis_data

    def load(self, _video_path, params=None):
        return self.analysis_data


def persist_analysis_data(
    connection,
    analysis_data: Mapping[str, Any],
    video_path: str | os.PathLike[str],
    *,
    payload_dir: str | os.PathLike[str],
    **kwargs,
) -> SnapshotResult:
    """Persist completed in-memory pipeline output without re-reading its cache."""
    if not isinstance(analysis_data, Mapping):
        raise TypeError("analysis_data must be a mapping")
    return persist_cached_analysis(
        connection,
        _InMemoryAnalysisCache(analysis_data),
        video_path,
        payload_dir=payload_dir,
        **kwargs,
    )
