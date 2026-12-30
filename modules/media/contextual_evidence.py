"""Build contextual-only evidence records from motion, scene, and audio analysis.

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


def _sequence(values, field):
    if values is None:
        return ()
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"{field} values must be a sequence")
    return values


def build_contextual_evidence(
    *,
    scenes=(),
    motion_peaks=(),
    motion_stops=(),
    audio_peaks=(),
    loudness_bursts=(),
    time_offset_seconds=0.0,
):
    """Return JSON-safe contextual records in source-video time.

    Motion peaks/stops, scene intervals, transient audio peaks, and local
    loudness excursions are context, not positive event detections. Generic
    per-frame motion/audio curves and waveform samples are intentionally
    omitted: they are dense, nonspecific signals.
    """
    offset = _finite_time(time_offset_seconds)
    if offset is None:
        raise ValueError("time_offset_seconds must be finite and non-negative")

    records = []
    for signal, source, values in (
        ("motion_peak", "motion_analysis", motion_peaks),
        ("motion_stop", "motion_analysis", motion_stops),
        ("audio_peak", "audio_peak_detection", audio_peaks),
    ):
        for raw_time in _sequence(values, signal):
            timestamp = _finite_time(raw_time)
            if timestamp is None:
                continue
            records.append({
                "event_type": signal,
                "source": source,
                "timestamp_seconds": offset + timestamp,
                "state": "unknown",
                "confidence": None,
                "contextual_only": True,
                "signal": signal,
            })

    for burst in _sequence(loudness_bursts, "loudness_bursts"):
        if not isinstance(burst, Mapping):
            continue
        start = _finite_time(burst.get("start"))
        end = _finite_time(burst.get("end"))
        if start is None or end is None or end <= start:
            continue
        peak = _finite_time(burst.get("peak_second"))
        if peak is None or peak < start or peak > end:
            peak = (start + end) / 2.0
        record = {
            "event_type": "loudness_burst",
            "source": "loudness_analysis",
            "timestamp_seconds": offset + peak,
            "state": "unknown",
            "confidence": None,
            "contextual_only": True,
            "signal": "loudness_burst",
            "context_start_seconds": offset + start,
            "context_end_seconds": offset + end,
        }
        z_score = burst.get("z")
        if (isinstance(z_score, (int, float)) and not isinstance(z_score, bool)
                and math.isfinite(z_score)):
            record["z_score"] = float(z_score)
        runs = burst.get("runs")
        if isinstance(runs, int) and not isinstance(runs, bool) and runs >= 1:
            record["runs"] = runs
        records.append(record)

    for scene in _sequence(scenes, "scenes"):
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
