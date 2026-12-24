"""Adapters between VideoHighlighter analysis cache and Mototurismo snapshots."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

SNAPSHOT_SCHEMA = "mototurismo-analysis/1"

_CACHE_FIELDS = {
    "video_path",
    "video_hash",
    "cached_at",
    "cache_version",
    "cache_complete",
    "analysis_signature",
    "analysis_parameters",
}


def _coverage(cache_data: Mapping[str, Any]) -> dict[str, str]:
    """Describe which analysis categories are represented in the cache."""
    transcript = cache_data.get("transcript")
    audio = cache_data.get("audio")

    return {
        "video_metadata": (
            "complete"
            if isinstance(cache_data.get("video_metadata"), Mapping)
            else "not_available"
        ),
        "transcript": (
            "complete"
            if isinstance(transcript, Mapping)
            and transcript.get("cached_full_transcript") is True
            else "partial"
            if isinstance(transcript, Mapping) and "segments" in transcript
            else "not_available"
        ),
        "objects": "complete" if "objects" in cache_data else "not_available",
        "actions": (
            "complete"
            if "actions_all" in cache_data or "actions" in cache_data
            else "not_available"
        ),
        "scenes": "complete" if "scenes" in cache_data else "not_available",
        "motion": (
            "complete"
            if any(
                key in cache_data
                for key in ("motion_events", "motion_peaks", "motion_curve")
            )
            else "not_available"
        ),
        "audio": (
            "complete" if isinstance(audio, Mapping) else "not_available"
        ),
    }


def adapt_cache_data(
    cache_data: Mapping[str, Any],
    *,
    video_id: str,
    snapshot_id: str,
    source_fingerprint: str,
) -> dict[str, Any]:
    """Convert a validated cache entry into a snapshot envelope and coverage."""
    if not isinstance(cache_data, Mapping):
        raise TypeError("cache_data must be a mapping")

    for value, field in (
        (video_id, "video_id"),
        (snapshot_id, "snapshot_id"),
        (source_fingerprint, "source_fingerprint"),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string")

    if cache_data.get("cache_complete") is not True:
        raise ValueError("Only complete analysis caches can become snapshots")

    analysis = {
        key: value
        for key, value in cache_data.items()
        if key not in _CACHE_FIELDS
    }

    pipeline_version = analysis.get("pipeline_version")
    if not isinstance(pipeline_version, str) or not pipeline_version.strip():
        raise ValueError("Cache is missing a valid pipeline_version")

    analysis["snapshot_id"] = snapshot_id
    analysis["video_id"] = video_id

    envelope = {
        "snapshot_schema": SNAPSHOT_SCHEMA,
        "snapshot_id": snapshot_id,
        "video_id": video_id,
        "source": {
            "content_fingerprint": source_fingerprint,
        },
        "analysis": {
            "snapshot_id": snapshot_id,
            "video_id": video_id,
            "pipeline_version": pipeline_version,
            "analysis_key": cache_data.get("analysis_signature", ""),
        },
        "payload": analysis,
    }

    json.dumps(envelope, ensure_ascii=False, allow_nan=False)

    return {
        "envelope": envelope,
        "coverage": _coverage(cache_data),
    }
