"""Typed records returned by the library repositories."""

from __future__ import annotations

import copy
import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from modules.media.coverage_evidence import CoverageResult
from modules.mototurismo.library.temporal_scope import TemporalScope


class _FrozenMapping(Mapping):
    """Read-only mapping whose deepcopy is a regular, mutable dictionary."""

    __slots__ = ("_data",)
    __hash__ = None

    def __init__(self, value: Mapping):
        object.__setattr__(self, "_data", MappingProxyType(dict(value)))

    def __getitem__(self, key: Any) -> Any:
        return self._data[key]

    def __iter__(self):
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError(f"{type(self).__name__} is immutable")

    def __deepcopy__(self, memo: dict[int, Any]) -> dict[Any, Any]:
        copied = {
            copy.deepcopy(key, memo): copy.deepcopy(value, memo)
            for key, value in self._data.items()
        }
        memo[id(self)] = copied
        return copied

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Mapping):
            return NotImplemented
        return dict(self.items()) == dict(other.items())


def _freeze(value: Any, active: set[int] | None = None) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("metadata numbers must be finite")
        return value

    active = set() if active is None else active
    if isinstance(value, Mapping):
        if id(value) in active:
            raise ValueError("metadata must not contain circular references")
        active.add(id(value))
        try:
            frozen = {}
            for key, item in value.items():
                if not isinstance(key, str):
                    raise TypeError("metadata object keys must be strings")
                frozen[key] = _freeze(item, active)
            return _FrozenMapping(frozen)
        finally:
            active.remove(id(value))
    if isinstance(value, (list, tuple)):
        if id(value) in active:
            raise ValueError("metadata must not contain circular references")
        active.add(id(value))
        try:
            return tuple(_freeze(item, active) for item in value)
        finally:
            active.remove(id(value))
    raise TypeError(
        f"metadata value of type {type(value).__name__} is not JSON-compatible"
    )


@dataclass(frozen=True)
class Trip:
    id: str
    name: str
    date_start: str | None
    date_end: str | None
    notes: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class VideoAsset:
    id: str
    trip_id: str | None
    original_path: str
    display_name: str
    duration: float | None
    fps: float | None
    width: int | None
    height: int | None
    file_size: int | None
    mtime_ns: int | None
    content_fingerprint: str | None
    active_snapshot_id: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class AnalysisSnapshot:
    id: str
    video_id: str
    parent_snapshot_id: str | None
    schema_version: str
    pipeline_version: str
    created_at: str
    completed_at: str | None
    source_fingerprint: str | None
    analysis_key: str
    parameters: Mapping[str, Any]
    model_versions: Mapping[str, Any]
    device: str
    coverage: Mapping[str, str]
    payload_ref: str | None
    content_checksum: str | None
    status: str
    validation_state: str
    validation_error: str | None
    scope_kind: str = "unknown"
    temporal_scope: TemporalScope | None = None
    coverage_run_id: str | None = None
    coverage_result: CoverageResult | None = None

    def __post_init__(self) -> None:
        if self.scope_kind not in {"full", "partial", "unknown"}:
            raise ValueError("scope_kind must be full, partial, or unknown")
        if self.scope_kind == "unknown":
            if self.temporal_scope is not None:
                raise ValueError("unknown scope_kind requires temporal_scope=None")
        elif not isinstance(self.temporal_scope, TemporalScope):
            raise TypeError("full and partial scope_kind require a TemporalScope")
        elif self.temporal_scope.scope_kind != self.scope_kind:
            raise ValueError("scope_kind must match temporal_scope.scope_kind")

        if (self.coverage_run_id is None) != (self.coverage_result is None):
            raise ValueError("coverage_run_id and coverage_result must be provided together")
        if self.coverage_run_id is not None:
            if not isinstance(self.coverage_run_id, str) or not self.coverage_run_id.strip():
                raise ValueError("coverage_run_id must be a non-empty string")
            if not isinstance(self.coverage_result, CoverageResult):
                raise TypeError("coverage_result must be a CoverageResult")

        object.__setattr__(self, "parameters", _freeze(self.parameters))
        object.__setattr__(self, "model_versions", _freeze(self.model_versions))
        object.__setattr__(self, "coverage", _freeze(self.coverage))


@dataclass(frozen=True)
class SnapshotValidation:
    snapshot_id: str
    payload_ref: str
    content_checksum: str
    coverage: Mapping[str, str]
    record_checksum: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "coverage", _freeze(self.coverage))


@dataclass(frozen=True)
class LibraryMoment:
    """Editorial selection anchored to a time interval in an original video."""

    id: str
    video_id: str
    category: str
    title: str | None
    description: str | None
    start_seconds: float
    end_seconds: float
    origin: str
    status: str
    created_at: str
    updated_at: str
