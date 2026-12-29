"""Build contextual-only evidence records from motion and scene analysis.

These signals enrich an already-detected event; they never create event
observations or moment proposals on their own.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence


def _finite_time(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        result = float(value)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(result) or result < 0:
        return None
    return result


def build_contextual_evidence(
    *,
    scenes=(),
    motion_peaks=(),
    motion_stops=(),
    time_offset_seconds=0.0,
):
    """Return JSON-safe contextual records in source-video time.

    Motion peaks/stops and scene intervals are context, not positive event
    detections. Generic per-frame motion events and motion-curve samples are
    intentionally omitted: they are dense, nonspecific signals.
    """
    offset = _finite_time(time_offset_seconds)
    if offset is None:
        raise ValueError("time_offset_seconds must be finite and non-negative")

    records = []
    for signal, values in (
        ("motion_peak", motion_peaks),
        ("motion_stop", motion_stops),
    ):
        if values is None:
            continue
        if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
            raise ValueError(f"{signal} values must be a sequence")
        for raw_time in values:
            timestamp = _finite_time(raw_time)
            if timestamp is None:
                continue
            records.append({
                "event_type": signal,
                "source": "motion_analysis",
                "timestamp_seconds": offset + timestamp,
                "state": "unknown",
                "confidence": None,
                "contextual_only": True,
                "signal": signal,
            })

    if scenes is not None:
        if isinstance(scenes, (str, bytes)) or not isinstance(scenes, Sequence):
            raise ValueError("scenes must be a sequence")
        for scene in scenes:
            if isinstance(scene, Mapping):
                raw_start, raw_end = scene.get("start"), scene.get("end")
            elif isinstance(scene, Sequence) and not isinstance(scene, (str, bytes)) and len(scene) == 2:
                raw_start, raw_end = scene
            else:
                continue
            start, end = _finite_time(raw_start), _finite_time(raw_end)
            if start is None or end is None or end <= start:
                continue
            source_start, source_end = offset + start, offset + end
            records.append({
                "event_type": "scene",
                "source": "scene_detection",
                "timestamp_seconds": (source_start + source_end) / 2.0,
                "state": "unknown",
                "confidence": None,
                "contextual_only": True,
                "scene_start_seconds": source_start,
                "scene_end_seconds": source_end,
            })

    return tuple(sorted(
        records,
        key=lambda item: (
            item["timestamp_seconds"], item["event_type"], item["source"]
        ),
    ))
