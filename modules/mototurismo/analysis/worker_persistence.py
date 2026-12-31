"""Connect pipeline analysis callbacks to immutable Mototurismo snapshots."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from modules.mototurismo.analysis.snapshot_service import persist_analysis_data


def persist_worker_analysis(
    recorder,
    video_path,
    analysis_data: Mapping[str, Any],
    analysis_parameters,
    from_cache,
):
    """Persist one video's analysis with only its own run-scoped evidence."""
    if not isinstance(analysis_data, Mapping):
        raise TypeError("analysis_data must be a mapping")

    payload = dict(analysis_data)
    stream_metadata = payload.pop("_coverage_stream_metadata", None)
    video_metadata = payload.get("video_metadata")
    if not isinstance(video_metadata, Mapping):
        video_metadata = None

    # The recorder query is scoped by both its run ID and this video's path.
    # A missing decoder event is not converted into an empty/full scope.
    has_evidence = bool(recorder.build(video_path).evidence)
    coverage_run_id = recorder.run_id if has_evidence else None

    duration = video_metadata.get("duration") if video_metadata else None
    if (
        isinstance(duration, bool)
        or not isinstance(duration, (int, float))
        or duration <= 0
    ):
        stream_metadata = None

    database_file = recorder.connection.execute(
        "PRAGMA database_list"
    ).fetchone()["file"]
    if not database_file:
        raise RuntimeError("Coverage recorder database must be a file-backed SQLite database")

    return persist_analysis_data(
        recorder.connection,
        payload,
        video_path,
        payload_dir=Path(database_file).expanduser().resolve().parent / "snapshots",
        cache_params=analysis_parameters,
        video_metadata=video_metadata,
        coverage_run_id=coverage_run_id,
        coverage_stream_metadata=stream_metadata,
    )


def persist_worker_analysis_with_reporting(
    recorder,
    log_fn,
    video_path,
    analysis_data: Mapping[str, Any],
    analysis_parameters,
    from_cache,
):
    """Persist analysis and report snapshot/generation outcomes distinctly."""
    try:
        result = persist_worker_analysis(
            recorder,
            video_path,
            analysis_data,
            analysis_parameters,
            from_cache,
        )
    except Exception as exc:
        log_fn(f"❌ Snapshot persistence failed; no snapshot was reported as persisted: {exc}")
        raise

    if result.moment_generation_error is not None:
        log_fn(
            f"📚 Snapshot persisted: {result.snapshot_id}; "
            f"⚠️ moment generation failed: {result.moment_generation_error}"
        )
    else:
        log_fn(
            f"📚 Snapshot persisted: {result.snapshot_id}; "
            f"moment generation completed "
            f"({result.generated_moment_count} created, "
            f"{result.existing_moment_count} already present, "
            f"{len(result.withheld_moments)} withheld)"
        )
    return result
