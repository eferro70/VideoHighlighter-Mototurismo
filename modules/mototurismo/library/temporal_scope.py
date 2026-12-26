"""Immutable temporal coverage contracts for Mototurismo snapshots."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

_UNSET = object()


def _number(value: Any, field: str, *, minimum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field} must be finite")
    if minimum is not None and result < minimum:
        raise ValueError(f"{field} must be >= {minimum}")
    return result


def _optional_number(value: Any, field: str) -> float | None:
    if value is None:
        return None
    return _number(value, field)


def _strict_keys(value: Mapping, expected: set[str], field: str) -> None:
    actual = set(value)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        raise ValueError(
            f"{field} fields mismatch; missing={missing}, extra={extra}"
        )


@dataclass(frozen=True)
class TemporalInterval:
    start_seconds: float
    end_seconds: float

    def __post_init__(self) -> None:
        start = _number(self.start_seconds, "start_seconds")
        end = _number(self.end_seconds, "end_seconds")
        if end <= start:
            raise ValueError("interval end_seconds must be greater than start_seconds")
        object.__setattr__(self, "start_seconds", start)
        object.__setattr__(self, "end_seconds", end)

    @property
    def duration_seconds(self) -> float:
        return self.end_seconds - self.start_seconds

    def to_dict(self) -> dict[str, float]:
        return {
            "start_seconds": self.start_seconds,
            "end_seconds": self.end_seconds,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> TemporalInterval:
        if not isinstance(value, Mapping):
            raise TypeError("interval must be an object")
        _strict_keys(
            value, {"start_seconds", "end_seconds"}, "interval"
        )
        return cls(**value)


@dataclass(frozen=True, init=False)
class TemporalStreamScope:
    coverage_intervals: tuple[TemporalInterval, ...]
    method: str
    measured: bool
    frame_rate_mode: str | None
    boundary_resolution_seconds: float | None
    first_pts_seconds: float | None
    last_pts_seconds: float | None
    sample_rate_hz: int | None
    limitations: tuple[str, ...] = ()

    def __init__(
        self,
        coverage: TemporalInterval | object = _UNSET,
        method: str = "",
        measured: bool = False,
        frame_rate_mode: str | None = None,
        boundary_resolution_seconds: float | None = None,
        first_pts_seconds: float | None = None,
        last_pts_seconds: float | None = None,
        sample_rate_hz: int | None = None,
        limitations: tuple[str, ...] = (),
        *,
        coverage_intervals: tuple[TemporalInterval, ...] | object = _UNSET,
    ) -> None:
        if coverage is not _UNSET and coverage_intervals is not _UNSET:
            raise ValueError("provide coverage or coverage_intervals, not both")
        if coverage is not _UNSET:
            if not isinstance(coverage, TemporalInterval):
                raise TypeError("coverage must be a TemporalInterval")
            intervals = (coverage,)
        elif coverage_intervals is _UNSET:
            intervals = ()
        else:
            if not isinstance(coverage_intervals, (tuple, list)):
                raise TypeError("coverage_intervals must be a sequence")
            intervals = tuple(coverage_intervals)
            if any(not isinstance(item, TemporalInterval) for item in intervals):
                raise TypeError("coverage_intervals must contain TemporalInterval objects")
            intervals = normalise_intervals(intervals)

        object.__setattr__(self, "coverage_intervals", intervals)
        object.__setattr__(self, "method", method)
        object.__setattr__(self, "measured", measured)
        object.__setattr__(self, "frame_rate_mode", frame_rate_mode)
        object.__setattr__(
            self, "boundary_resolution_seconds", boundary_resolution_seconds
        )
        object.__setattr__(self, "first_pts_seconds", first_pts_seconds)
        object.__setattr__(self, "last_pts_seconds", last_pts_seconds)
        object.__setattr__(self, "sample_rate_hz", sample_rate_hz)
        object.__setattr__(self, "limitations", limitations)
        self.__post_init__()

    def __post_init__(self) -> None:
        if not isinstance(self.coverage_intervals, tuple) or any(
            not isinstance(interval, TemporalInterval)
            for interval in self.coverage_intervals
        ):
            raise TypeError("coverage_intervals must contain TemporalInterval objects")

        if not isinstance(self.method, str) or not self.method.strip():
            raise ValueError("method must not be empty")

        if not isinstance(self.measured, bool):
            raise TypeError("measured must be a boolean")

        if self.frame_rate_mode not in {None, "cfr", "vfr", "unknown"}:
            raise ValueError("invalid frame_rate_mode")

        resolution = _optional_number(
            self.boundary_resolution_seconds,
            "boundary_resolution_seconds",
        )
        if resolution is not None and resolution <= 0:
            raise ValueError("boundary_resolution_seconds must be positive")

        first = _optional_number(self.first_pts_seconds, "first_pts_seconds")
        last = _optional_number(self.last_pts_seconds, "last_pts_seconds")

        if (first is None) != (last is None):
            raise ValueError("first_pts_seconds and last_pts_seconds must be paired")

        if first is not None and last is not None and last < first:
            raise ValueError("last_pts_seconds must not precede first_pts_seconds")

        if not self.measured and any(
            value is not None for value in (resolution, first, last)
        ):
            raise ValueError("unmeasured streams cannot claim measured boundaries")
        if not self.measured and self.coverage_intervals:
            raise ValueError("unmeasured streams cannot claim coverage")

        if self.sample_rate_hz is not None:
            if (
                isinstance(self.sample_rate_hz, bool)
                or not isinstance(self.sample_rate_hz, int)
                or self.sample_rate_hz <= 0
            ):
                raise ValueError("sample_rate_hz must be a positive integer")

        if not isinstance(self.limitations, (tuple, list)):
            raise TypeError("limitations must be a sequence")

        limitations = tuple(self.limitations)
        if any(not isinstance(item, str) or not item.strip() for item in limitations):
            raise ValueError("limitations must contain non-empty strings")

        object.__setattr__(self, "boundary_resolution_seconds", resolution)
        object.__setattr__(self, "first_pts_seconds", first)
        object.__setattr__(self, "last_pts_seconds", last)
        object.__setattr__(self, "limitations", limitations)

    @property
    def coverage(self) -> TemporalInterval | None:
        if len(self.coverage_intervals) > 1:
            raise ValueError("coverage is ambiguous for multiple intervals")
        return self.coverage_intervals[0] if self.coverage_intervals else None

    def to_dict(self, schema_version: int = 2) -> dict[str, Any]:
        if schema_version == 1:
            coverage = self.coverage
            if coverage is None:
                raise ValueError("schema_version 1 requires one coverage interval")
            interval_data = {"coverage": coverage.to_dict()}
        elif schema_version == 2:
            interval_data = {
                "coverage_intervals": [
                    interval.to_dict() for interval in self.coverage_intervals
                ]
            }
        else:
            raise ValueError("unsupported temporal scope schema_version")
        return {
            **interval_data,
            "method": self.method,
            "measured": self.measured,
            "frame_rate_mode": self.frame_rate_mode,
            "boundary_resolution_seconds": self.boundary_resolution_seconds,
            "first_pts_seconds": self.first_pts_seconds,
            "last_pts_seconds": self.last_pts_seconds,
            "sample_rate_hz": self.sample_rate_hz,
            "limitations": list(self.limitations),
        }

    @classmethod
    def from_dict(
        cls, value: Mapping[str, Any], schema_version: int = 2
    ) -> TemporalStreamScope:
        if not isinstance(value, Mapping):
            raise TypeError("stream scope must be an object")
        if schema_version == 1:
            interval_key = "coverage"
        elif schema_version == 2:
            interval_key = "coverage_intervals"
        else:
            raise ValueError("unsupported temporal scope schema_version")
        _strict_keys(
            value,
            {
                interval_key,
                "method",
                "measured",
                "frame_rate_mode",
                "boundary_resolution_seconds",
                "first_pts_seconds",
                "last_pts_seconds",
                "sample_rate_hz",
                "limitations",
            },
            "stream scope",
        )
        data = dict(value)
        if interval_key == "coverage":
            data["coverage"] = TemporalInterval.from_dict(data["coverage"])
        else:
            intervals = data["coverage_intervals"]
            if not isinstance(intervals, (list, tuple)):
                raise TypeError("coverage_intervals must be a sequence")
            data["coverage_intervals"] = tuple(
                TemporalInterval.from_dict(interval) for interval in intervals
            )
        limitations = data["limitations"]
        if not isinstance(limitations, (list, tuple)):
            raise TypeError("limitations must be a sequence")
        data["limitations"] = tuple(limitations)
        return cls(**data)


@dataclass(frozen=True, init=False)
class TemporalScope:
    """Temporal scope with duration measured over common stream coverage."""

    schema_version: int
    scope_kind: str
    timebase: str
    clock_origin: str
    source_duration_seconds: float
    requested: TemporalInterval
    processed_duration_seconds: float
    streams: Mapping[str, TemporalStreamScope]

    def __init__(
        self,
        schema_version: int | object = _UNSET,
        scope_kind: str | object = _UNSET,
        timebase: str | object = _UNSET,
        clock_origin: str | object = _UNSET,
        source_duration_seconds: float | object = _UNSET,
        requested: TemporalInterval | object = _UNSET,
        processed_duration_seconds: float | object = _UNSET,
        streams: Mapping[str, TemporalStreamScope] | object = _UNSET,
    ) -> None:
        required = {
            "scope_kind": scope_kind,
            "timebase": timebase,
            "clock_origin": clock_origin,
            "source_duration_seconds": source_duration_seconds,
            "requested": requested,
            "processed_duration_seconds": processed_duration_seconds,
            "streams": streams,
        }
        missing = [name for name, value in required.items() if value is _UNSET]
        if missing:
            raise TypeError(
                f"missing required TemporalScope arguments: {', '.join(missing)}"
            )

        object.__setattr__(
            self,
            "schema_version",
            2 if schema_version is _UNSET else schema_version,
        )
        for name, value in required.items():
            object.__setattr__(self, name, value)
        self.__post_init__()

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version not in {1, 2}
        ):
            raise ValueError("unsupported temporal scope schema_version")
        if self.scope_kind not in {"full", "partial"}:
            raise ValueError("scope_kind must be full or partial")

        if self.timebase != "source_presentation_seconds":
            raise ValueError("unsupported timebase")

        if self.clock_origin != "first_valid_video_pts":
            raise ValueError("unsupported clock_origin")

        source_duration = _number(
            self.source_duration_seconds,
            "source_duration_seconds",
            minimum=0.0,
        )
        processed_duration = _number(
            self.processed_duration_seconds,
            "processed_duration_seconds",
            minimum=0.0,
        )

        if not isinstance(self.requested, TemporalInterval):
            raise TypeError("requested must be a TemporalInterval")

        if self.requested.start_seconds < 0.0:
            raise ValueError("requested interval start_seconds must be non-negative")

        if self.requested.end_seconds > source_duration:
            raise ValueError("requested interval exceeds source duration")

        if not isinstance(self.streams, Mapping) or not self.streams:
            raise ValueError("streams must be a non-empty mapping")

        streams = dict(self.streams)
        if set(streams) - {"audio", "video"}:
            raise ValueError("streams may contain only audio and video")
        if "video" not in streams:
            raise ValueError("video stream coverage is required")

        if any(
            not isinstance(name, str)
            or not isinstance(stream, TemporalStreamScope)
            for name, stream in streams.items()
        ):
            raise TypeError("streams must map names to TemporalStreamScope objects")

        if self.schema_version == 1 and any(
            len(stream.coverage_intervals) > 1 for stream in streams.values()
        ):
            raise ValueError(
                "schema_version 1 supports at most one coverage interval per stream"
            )

        if any(not stream.coverage_intervals for stream in streams.values()):
            raise ValueError("known scopes require coverage for every selected stream")

        effective_duration = _common_coverage_duration(self.requested, streams)
        if effective_duration <= 0.0:
            raise ValueError("known scopes require positive common stream coverage")
        if processed_duration != effective_duration:
            raise ValueError(
                "processed duration must match effective common stream coverage"
            )

        if self.scope_kind == "full":
            if (
                self.requested.start_seconds != 0.0
                or self.requested.end_seconds != source_duration
            ):
                raise ValueError("full scope must request the entire source")

            for stream in streams.values():
                if not _covers_interval(
                    stream.coverage_intervals,
                    TemporalInterval(0.0, source_duration),
                ):
                    raise ValueError(
                        "full scope requires full coverage for every stream"
                    )

        object.__setattr__(self, "source_duration_seconds", source_duration)
        object.__setattr__(self, "processed_duration_seconds", processed_duration)
        object.__setattr__(self, "streams", MappingProxyType(streams))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "scope_kind": self.scope_kind,
            "timebase": self.timebase,
            "clock_origin": self.clock_origin,
            "source_duration_seconds": self.source_duration_seconds,
            "requested": self.requested.to_dict(),
            "processed_duration_seconds": self.processed_duration_seconds,
            "streams": {
                name: stream.to_dict(self.schema_version)
                for name, stream in self.streams.items()
            },
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> TemporalScope:
        if not isinstance(value, Mapping):
            raise TypeError("temporal scope document must be an object")

        _strict_keys(
            value,
            {
                "schema_version",
                "scope_kind",
                "timebase",
                "clock_origin",
                "source_duration_seconds",
                "requested",
                "processed_duration_seconds",
                "streams",
            },
            "temporal scope",
        )

        data = dict(value)
        data["requested"] = TemporalInterval.from_dict(data["requested"])

        if not isinstance(data["streams"], Mapping):
            raise TypeError("streams must be an object")

        data["streams"] = {
            name: TemporalStreamScope.from_dict(stream, data["schema_version"])
            for name, stream in data["streams"].items()
        }

        return cls(**data)


def _common_coverage_duration(
    requested: TemporalInterval,
    streams: Mapping[str, TemporalStreamScope],
) -> float:
    common = [(requested.start_seconds, requested.end_seconds)]
    for stream in streams.values():
        common = _intersect_intervals(common, stream.coverage_intervals)
        if not common:
            return 0.0
    return sum(end - start for start, end in common)


def normalise_intervals(
    intervals: tuple[TemporalInterval, ...],
) -> tuple[TemporalInterval, ...]:
    ordered = sorted(intervals, key=lambda interval: (interval.start_seconds, interval.end_seconds))
    merged: list[TemporalInterval] = []
    for interval in ordered:
        if merged and interval.start_seconds < merged[-1].end_seconds:
            previous = merged[-1]
            merged[-1] = TemporalInterval(
                previous.start_seconds,
                max(previous.end_seconds, interval.end_seconds),
            )
        else:
            merged.append(interval)
    return tuple(merged)

# Backward compatibility for existing internal consumers.
_normalise_intervals = normalise_intervals


def _intersect_intervals(
    left: tuple[tuple[float, float], ...] | list[tuple[float, float]],
    right: tuple[TemporalInterval, ...],
) -> list[tuple[float, float]]:
    intersections: list[tuple[float, float]] = []
    left_index = right_index = 0
    while left_index < len(left) and right_index < len(right):
        left_start, left_end = left[left_index]
        right_interval = right[right_index]
        start = max(left_start, right_interval.start_seconds)
        end = min(left_end, right_interval.end_seconds)
        if start < end:
            intersections.append((start, end))
        if left_end <= right_interval.end_seconds:
            left_index += 1
        else:
            right_index += 1
    return intersections


def _covers_interval(
    coverage: tuple[TemporalInterval, ...], requested: TemporalInterval
) -> bool:
    cursor = requested.start_seconds
    for interval in coverage:
        if interval.end_seconds <= cursor:
            continue
        if interval.start_seconds > cursor:
            return False
        cursor = max(cursor, interval.end_seconds)
        if cursor >= requested.end_seconds:
            return True
    return False
