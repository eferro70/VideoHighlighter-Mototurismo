"""Creation, validation, finalization, and activation of analysis snapshots."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import uuid
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence

from modules.media.coverage_evidence import CoverageResult
from modules.mototurismo.library.database import transaction, utc_now
from modules.mototurismo.library.entities import (
    AnalysisSnapshot,
    SnapshotValidation,
    VideoAsset,
)
from modules.mototurismo.library.errors import SnapshotError
from modules.mototurismo.library.repositories.video_assets import _video_asset
from modules.mototurismo.library.temporal_scope import TemporalScope

_BLOCK_SIZE = 1024 * 1024
_COVERAGE_STATES = frozenset({"complete", "partial", "not_available"})
PayloadIntegrity = Literal["intact", "missing", "checksum_mismatch"]


def _json_compatible(value: Any, active: set[int] | None = None) -> Any:
    active = set() if active is None else active
    if isinstance(value, Mapping):
        if id(value) in active:
            raise ValueError("metadata must not contain circular references")
        active.add(id(value))
        try:
            compatible = {}
            for key, item in value.items():
                if not isinstance(key, str):
                    raise TypeError("metadata object keys must be strings")
                compatible[key] = _json_compatible(item, active)
            return compatible
        finally:
            active.remove(id(value))
    if isinstance(value, (list, tuple)):
        if id(value) in active:
            raise ValueError("metadata must not contain circular references")
        active.add(id(value))
        try:
            return [_json_compatible(item, active) for item in value]
        finally:
            active.remove(id(value))
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value
    raise TypeError(
        f"metadata value of type {type(value).__name__} is not JSON-compatible"
    )


def _snapshot(row: sqlite3.Row | None) -> AnalysisSnapshot | None:
    if row is None:
        return None
    values = dict(row)
    values["parameters"] = json.loads(values.pop("parameters_json"))
    values["model_versions"] = json.loads(values.pop("model_versions_json"))
    values["coverage"] = json.loads(values.pop("coverage_json"))
    temporal_scope_json = values.pop("temporal_scope_json")
    coverage_result_json = values.pop("coverage_result_json")
    values["coverage_result"] = (
        None
        if coverage_result_json is None
        else CoverageResult.from_dict(json.loads(coverage_result_json))
    )
    values["temporal_scope"] = (
        None
        if temporal_scope_json is None
        else TemporalScope.from_dict(json.loads(temporal_scope_json))
    )
    return AnalysisSnapshot(**values)


def _json_object(value: Mapping[str, Any], field: str) -> str:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field} must be a mapping")
    return json.dumps(
        _json_compatible(value),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def _normalise_payload_ref(path: str | os.PathLike[str]) -> str:
    raw = os.fsdecode(os.fspath(path)).strip()
    if not raw:
        raise ValueError("Snapshot payload reference must not be empty")
    return os.path.abspath(os.path.expanduser(raw))


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(_BLOCK_SIZE), b""):
            digest.update(block)
    return digest.hexdigest()


def _snapshot_record_checksum(snapshot: AnalysisSnapshot) -> str:
    record = {
        "id": snapshot.id,
        "video_id": snapshot.video_id,
        "parent_snapshot_id": snapshot.parent_snapshot_id,
        "schema_version": snapshot.schema_version,
        "pipeline_version": snapshot.pipeline_version,
        "created_at": snapshot.created_at,
        "source_fingerprint": snapshot.source_fingerprint,
        "analysis_key": snapshot.analysis_key,
        "parameters": snapshot.parameters,
        "model_versions": snapshot.model_versions,
        "device": snapshot.device,
        "coverage": snapshot.coverage,
        "scope_kind": snapshot.scope_kind,
        "temporal_scope": (
            None
            if snapshot.temporal_scope is None
            else snapshot.temporal_scope.to_dict()
        ),
        "coverage_run_id": snapshot.coverage_run_id,
        "coverage_result": (
            None
            if snapshot.coverage_result is None
            else snapshot.coverage_result.to_dict()
        ),
        "payload_ref": snapshot.payload_ref,
        "status": snapshot.status,
        "validation_state": snapshot.validation_state,
    }
    encoded = json.dumps(
        _json_compatible(record),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON numeric constant: {value}")


def _read_payload(path: str) -> Mapping[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as source:
            payload = json.load(source, parse_constant=_reject_json_constant)
    except (OSError, UnicodeError, ValueError) as exc:
        raise SnapshotError(f"Snapshot payload is unavailable or invalid JSON: {path}") from exc
    if not isinstance(payload, dict):
        raise SnapshotError("Snapshot payload must be a JSON object")
    return payload


def _validate_payload_envelope(
    snapshot: AnalysisSnapshot, payload: Mapping[str, Any]
) -> None:
    if payload.get("snapshot_schema") != snapshot.schema_version:
        raise SnapshotError("Payload snapshot_schema does not match the database record")
    if "payload" not in payload:
        raise SnapshotError("Snapshot payload must include its payload object")
    if not isinstance(payload["payload"], dict):
        raise SnapshotError("Snapshot payload.payload must be a JSON object")
    if payload.get("snapshot_id") not in (None, snapshot.id):
        raise SnapshotError("Payload snapshot_id does not match the database record")
    if payload.get("video_id") not in (None, snapshot.video_id):
        raise SnapshotError("Payload video_id does not match the database record")

    source = payload.get("source")
    if "source" in payload and not isinstance(source, dict):
        raise SnapshotError("Payload source must be a JSON object")
    if isinstance(source, dict) and "content_fingerprint" in source:
        if source["content_fingerprint"] != snapshot.source_fingerprint:
            raise SnapshotError(
                "Payload source fingerprint does not match the database record"
            )

    payload_analysis = payload.get("analysis")
    if not isinstance(payload_analysis, dict):
        raise SnapshotError("Snapshot payload.analysis must be a JSON object")
    if payload_analysis.get("snapshot_id") not in (None, snapshot.id):
        raise SnapshotError("Payload snapshot_id does not match the database record")
    if payload_analysis.get("video_id") not in (None, snapshot.video_id):
        raise SnapshotError("Payload video_id does not match the database record")
    if payload_analysis.get("pipeline_version") != snapshot.pipeline_version:
        raise SnapshotError("Payload pipeline_version does not match the database record")


def _validate_coverage(
    coverage: Mapping[str, str], required_coverage: Sequence[str]
) -> None:
    if not isinstance(coverage, Mapping):
        raise ValueError("coverage must be a mapping of category names to states")
    if any(
        not isinstance(key, str) or not key.strip()
        or not isinstance(state, str) or state not in _COVERAGE_STATES
        for key, state in coverage.items()
    ):
        raise ValueError("coverage must use non-empty categories and defined states")
    if isinstance(required_coverage, (str, bytes)) or not isinstance(
        required_coverage, Sequence
    ):
        raise ValueError("required_coverage must be a sequence of category names")
    if any(not isinstance(key, str) or not key.strip() for key in required_coverage):
        raise ValueError("required coverage categories must be non-empty strings")
    missing = [
        key for key in required_coverage
        if coverage.get(key) != "complete"
    ]
    if missing:
        raise SnapshotError(
            f"Snapshot does not have complete required coverage: {', '.join(missing)}"
        )


class AnalysisSnapshotRepository:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def create(
        self,
        *,
        video_id: str,
        schema_version: str,
        pipeline_version: str,
        analysis_key: str,
        payload_ref: str | os.PathLike[str],
        parameters: Mapping[str, Any] | None = None,
        model_versions: Mapping[str, Any] | None = None,
        coverage: Mapping[str, str] | None = None,
        source_fingerprint: str | None = None,
        parent_snapshot_id: str | None = None,
        snapshot_id: str | None = None,
        temporal_scope: TemporalScope | None = None,
        coverage_run_id: str | None = None,
        coverage_result: CoverageResult | None = None,
    ) -> AnalysisSnapshot:
        for value, field in (
            (schema_version, "schema_version"),
            (pipeline_version, "pipeline_version"),
            (analysis_key, "analysis_key"),
        ):
            if not isinstance(value, str):
                raise ValueError(f"{field} must be a string")
            if not value.strip():
                raise ValueError(f"{field} must not be empty")
        if source_fingerprint is not None and (
            not isinstance(source_fingerprint, str) or not source_fingerprint.strip()
        ):
            raise ValueError("source_fingerprint must be a non-empty string or None")
        if source_fingerprint is not None:
            source_fingerprint = source_fingerprint.strip()
        if parameters is not None and not isinstance(parameters, Mapping):
            raise ValueError("parameters must be a mapping")
        if model_versions is not None and not isinstance(model_versions, Mapping):
            raise ValueError("model_versions must be a mapping")
        if coverage is not None:
            _validate_coverage(coverage, ())
        if not isinstance(video_id, str) or not video_id.strip():
            raise ValueError("video_id must be a non-empty string")
        if parent_snapshot_id is not None and not isinstance(parent_snapshot_id, str):
            raise ValueError("parent_snapshot_id must be a string or None")
        if snapshot_id is not None and not isinstance(snapshot_id, str):
            raise ValueError("snapshot_id must be a string or None")
        if temporal_scope is not None and not isinstance(temporal_scope, TemporalScope):
            raise TypeError("temporal_scope must be a TemporalScope or None")
        if (coverage_run_id is None) != (coverage_result is None):
            raise ValueError("coverage_run_id and coverage_result must be provided together")
        if coverage_run_id is not None:
            if not isinstance(coverage_run_id, str) or not coverage_run_id.strip():
                raise ValueError("coverage_run_id must be a non-empty string")
            coverage_run_id = coverage_run_id.strip()
            if not isinstance(coverage_result, CoverageResult):
                raise TypeError("coverage_result must be a CoverageResult")
        now = utc_now()
        identifier = snapshot_id or str(uuid.uuid4())
        payload_path = _normalise_payload_ref(payload_ref)
        scope_kind = (
            "unknown" if temporal_scope is None else temporal_scope.scope_kind
        )
        temporal_scope_json = (
            None
            if temporal_scope is None
            else _json_object(temporal_scope.to_dict(), "temporal_scope")
        )
        coverage_result_json = (
            None
            if coverage_result is None
            else _json_object(coverage_result.to_dict(), "coverage_result")
        )
        with transaction(self.connection):
            self.connection.execute(
                """
                INSERT INTO analysis_snapshots(
                    id, video_id, parent_snapshot_id, schema_version,
                    pipeline_version, created_at, source_fingerprint,
                    analysis_key, parameters_json, model_versions_json,
                    device, coverage_json, payload_ref, status, validation_state,
                    scope_kind, temporal_scope_json, coverage_run_id,
                    coverage_result_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CPU', ?, ?, 'building', 'pending', ?, ?, ?, ?)
                """,
                (
                    identifier,
                    video_id,
                    parent_snapshot_id,
                    schema_version,
                    pipeline_version,
                    now,
                    source_fingerprint,
                    analysis_key,
                    _json_object(
                        {} if parameters is None else parameters, "parameters"
                    ),
                    _json_object(
                        {} if model_versions is None else model_versions,
                        "model_versions",
                    ),
                    _json_object({} if coverage is None else coverage, "coverage"),
                    payload_path,
                    scope_kind,
                    temporal_scope_json,
                    coverage_run_id,
                    coverage_result_json,
                ),
            )
        snapshot = self.get(identifier)
        if snapshot is None:
            raise RuntimeError("Created analysis snapshot could not be read back")
        return snapshot

    def get(self, snapshot_id: str) -> AnalysisSnapshot | None:
        row = self.connection.execute(
            "SELECT * FROM analysis_snapshots WHERE id = ?", (snapshot_id,)
        ).fetchone()
        return _snapshot(row)

    def list_for_video(self, video_id: str) -> list[AnalysisSnapshot]:
        rows = self.connection.execute(
            """
            SELECT * FROM analysis_snapshots
            WHERE video_id = ?
            ORDER BY created_at, id
            """,
            (video_id,),
        ).fetchall()
        return [
            snapshot for row in rows
            if (snapshot := _snapshot(row)) is not None
        ]

    def validate(
        self,
        snapshot_id: str,
        *,
        required_coverage: Sequence[str] = (),
    ) -> SnapshotValidation:
        """Validate a snapshot; callers must keep its external payload immutable.

        The payload file can change between validation and completion. Completion
        rechecks its checksum, but the application cannot prevent later external
        modifications to that file.
        """
        snapshot = self.get(snapshot_id)
        if snapshot is None:
            raise KeyError(f"Unknown analysis snapshot: {snapshot_id}")
        if snapshot.status != "building":
            raise SnapshotError("Only a building snapshot can be validated")
        if not snapshot.payload_ref:
            raise SnapshotError("Snapshot has no payload reference")

        payload = _read_payload(snapshot.payload_ref)
        _validate_payload_envelope(snapshot, payload)

        _validate_coverage(snapshot.coverage, required_coverage)
        parent = self.get(snapshot.parent_snapshot_id) if snapshot.parent_snapshot_id else None
        if snapshot.parent_snapshot_id and parent is None:
            raise SnapshotError("Snapshot parent does not exist")
        if parent:
            if parent.status != "completed" or parent.validation_state != "validated":
                raise SnapshotError("Snapshot parent must be completed and validated")
            if (
                not parent.source_fingerprint
                or not snapshot.source_fingerprint
                or parent.source_fingerprint != snapshot.source_fingerprint
            ):
                raise SnapshotError("Snapshot parent has a different source fingerprint")

        try:
            checksum = _sha256_file(snapshot.payload_ref)
        except OSError as exc:
            raise SnapshotError(
                f"Cannot read snapshot payload: {snapshot.payload_ref}"
            ) from exc
        return SnapshotValidation(
            snapshot_id=snapshot.id,
            payload_ref=snapshot.payload_ref,
            content_checksum=checksum,
            coverage=snapshot.coverage,
            record_checksum=_snapshot_record_checksum(snapshot),
        )

    def complete(self, validation: SnapshotValidation) -> AnalysisSnapshot:
        if not isinstance(validation, SnapshotValidation):
            raise TypeError("complete() requires a SnapshotValidation result")
        with transaction(self.connection):
            snapshot = self.get(validation.snapshot_id)
            if snapshot is None:
                raise KeyError(f"Unknown analysis snapshot: {validation.snapshot_id}")
            if snapshot.status != "building":
                raise SnapshotError("Only a building snapshot can be completed")
            if snapshot.payload_ref != validation.payload_ref:
                raise SnapshotError("Payload reference changed after validation")
            if snapshot.coverage != validation.coverage:
                raise SnapshotError("Coverage changed after validation")
            if _snapshot_record_checksum(snapshot) != validation.record_checksum:
                raise SnapshotError("Snapshot metadata changed after validation")
            payload = _read_payload(snapshot.payload_ref)
            _validate_payload_envelope(snapshot, payload)
            try:
                checksum = _sha256_file(snapshot.payload_ref)
            except OSError as exc:
                raise SnapshotError("Snapshot payload disappeared after validation") from exc
            if checksum != validation.content_checksum:
                raise SnapshotError("Snapshot payload changed after validation")

            changed = self.connection.execute(
                """
                UPDATE analysis_snapshots
                SET status = 'completed', validation_state = 'validated',
                    completed_at = ?, content_checksum = ?
                WHERE id = ? AND status = 'building'
                """,
                (utc_now(), checksum, snapshot.id),
            ).rowcount
            if changed != 1:
                raise SnapshotError("Snapshot could not be finalized")
        snapshot = self.get(validation.snapshot_id)
        if snapshot is None:
            raise RuntimeError("Completed analysis snapshot could not be read back")
        return snapshot

    def fail(self, snapshot_id: str, reason: str) -> AnalysisSnapshot:
        if not isinstance(reason, str):
            raise ValueError("Failure reason must be a string")
        if not reason.strip():
            raise ValueError("Failure reason must not be empty")
        with transaction(self.connection):
            changed = self.connection.execute(
                """
                UPDATE analysis_snapshots
                SET status = 'failed', validation_state = 'failed',
                    validation_error = ?
                WHERE id = ? AND status = 'building'
                """,
                (reason, snapshot_id),
            ).rowcount
            if changed != 1:
                raise SnapshotError("Only a building snapshot can be marked failed")
        snapshot = self.get(snapshot_id)
        if snapshot is None:
            raise RuntimeError("Failed analysis snapshot could not be read back")
        return snapshot

    def activate(
        self,
        video_id: str,
        snapshot_id: str,
        *,
        required_coverage: Sequence[str] = (),
    ) -> VideoAsset:
        with transaction(self.connection, "IMMEDIATE"):
            row = self.connection.execute(
                """
                SELECT * FROM analysis_snapshots
                WHERE id = ? AND video_id = ?
                """,
                (snapshot_id, video_id),
            ).fetchone()
            snapshot = _snapshot(row)
            if snapshot is None:
                raise SnapshotError("Snapshot does not belong to the requested video")
            if snapshot.status != "completed" or snapshot.validation_state != "validated":
                raise SnapshotError("Only a completed, validated snapshot can be activated")
            if not snapshot.payload_ref or not snapshot.content_checksum:
                raise SnapshotError("Validated snapshot has no payload reference/checksum")
            video = self.connection.execute(
                "SELECT content_fingerprint FROM video_assets WHERE id = ?",
                (video_id,),
            ).fetchone()
            if video is None:
                raise SnapshotError(f"Unknown video asset: {video_id}")
            current_fingerprint = video["content_fingerprint"]
            if current_fingerprint != snapshot.source_fingerprint:
                raise SnapshotError(
                    "Snapshot source fingerprint does not match the current video asset"
                )

            _validate_coverage(snapshot.coverage, required_coverage)
            payload = _read_payload(snapshot.payload_ref)
            _validate_payload_envelope(snapshot, payload)
            try:
                checksum = _sha256_file(snapshot.payload_ref)
            except OSError as exc:
                raise SnapshotError("Snapshot payload is unavailable") from exc
            if checksum != snapshot.content_checksum:
                raise SnapshotError("Snapshot payload checksum does not match")

            changed = self.connection.execute(
                """
                UPDATE video_assets
                SET active_snapshot_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (snapshot_id, utc_now(), video_id),
            ).rowcount
            if changed != 1:
                raise SnapshotError(f"Unknown video asset: {video_id}")
            asset = self.connection.execute(
                "SELECT * FROM video_assets WHERE id = ?", (video_id,)
            ).fetchone()
        result = _video_asset(asset)
        if result is None:
            raise RuntimeError("Activated video asset could not be read back")
        return result

    def active_for_video(self, video_id: str) -> AnalysisSnapshot | None:
        row = self.connection.execute(
            """
            SELECT snapshot.*
            FROM video_assets AS video
            JOIN analysis_snapshots AS snapshot
              ON snapshot.id = video.active_snapshot_id
             AND snapshot.video_id = video.id
             AND snapshot.source_fingerprint IS video.content_fingerprint
            WHERE video.id = ?
            """,
            (video_id,),
        ).fetchone()
        snapshot = _snapshot(row)
        if snapshot is None:
            return None
        integrity = self.payload_integrity(snapshot.id)
        if integrity == "missing":
            raise SnapshotError("Active snapshot payload file is missing")
        if integrity == "checksum_mismatch":
            raise SnapshotError("Active snapshot payload checksum does not match")
        return snapshot

    def payload_integrity(self, snapshot_id: str) -> PayloadIntegrity:
        """Return whether a snapshot payload is intact, missing, or changed."""
        snapshot = self.get(snapshot_id)
        if snapshot is None:
            raise KeyError(f"Unknown analysis snapshot: {snapshot_id}")
        if snapshot.status != "completed" or snapshot.validation_state != "validated":
            raise SnapshotError("Payload integrity is available for completed snapshots")
        if not snapshot.payload_ref:
            return "missing"
        if not snapshot.content_checksum:
            return "checksum_mismatch"
        try:
            mode = os.stat(snapshot.payload_ref).st_mode
        except FileNotFoundError:
            return "missing"
        except OSError as exc:
            raise SnapshotError(
                f"Cannot inspect snapshot payload: {snapshot.payload_ref}"
            ) from exc
        if not stat.S_ISREG(mode):
            return "missing"
        try:
            checksum = _sha256_file(snapshot.payload_ref)
        except FileNotFoundError:
            return "missing"
        except OSError as exc:
            raise SnapshotError(
                f"Cannot read snapshot payload: {snapshot.payload_ref}"
            ) from exc
        return "intact" if checksum == snapshot.content_checksum else "checksum_mismatch"

    def read_active_payload(
        self, video: VideoAsset
    ) -> tuple[str, AnalysisSnapshot | None, Mapping[str, Any] | None]:
        """Read the active snapshot payload without modifying library data."""
        if not isinstance(video, VideoAsset):
            raise TypeError("read_active_payload() requires a VideoAsset")

        if video.active_snapshot_id is None:
            return "not_analyzed", None, None

        snapshot = self.get(video.active_snapshot_id)
        if snapshot is None:
            return "invalid", None, None

        if snapshot.video_id != video.id:
            return "invalid", snapshot, None

        if snapshot.source_fingerprint != video.content_fingerprint:
            return "invalid", snapshot, None

        if snapshot.status != "completed" or snapshot.validation_state != "validated":
            return "invalid", snapshot, None

        try:
            integrity = self.payload_integrity(snapshot.id)
        except KeyError:
            return "invalid", snapshot, None
        except SnapshotError as exc:
            if isinstance(exc.__cause__, OSError):
                return "unavailable", snapshot, None
            return "invalid", snapshot, None
        except OSError:
            return "unavailable", snapshot, None

        if integrity == "missing":
            return "unavailable", snapshot, None

        if integrity == "checksum_mismatch":
            return "invalid", snapshot, None

        try:
            payload = _read_payload(snapshot.payload_ref)
            _validate_payload_envelope(snapshot, payload)
        except SnapshotError as exc:
            if isinstance(exc.__cause__, OSError):
                return "unavailable", snapshot, None
            return "invalid", snapshot, None

        return "available", snapshot, payload
