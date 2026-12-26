"""Accept structurally valid TemporalScope v1 and v2 snapshot metadata."""

from __future__ import annotations

import hashlib
import sqlite3

VERSION = 5
NAME = "temporal_scope_v2"

_ROOT_KEYS = (
    "'schema_version', 'scope_kind', 'timebase', 'clock_origin', "
    "'source_duration_seconds', 'requested', "
    "'processed_duration_seconds', 'streams'"
)
_STREAM_KEYS = (
    "'coverage', 'method', 'measured', 'frame_rate_mode', "
    "'boundary_resolution_seconds', 'first_pts_seconds', "
    "'last_pts_seconds', 'sample_rate_hz', 'limitations'"
)
_INTERVAL_KEYS = "'start_seconds', 'end_seconds'"
_BAD_STREAM_METADATA = """
    OR json_type(stream.value, '$.method') IS NOT 'text'
    OR COALESCE(
        json_type(stream.value, '$.measured') NOT IN ('true', 'false'),
        1
    )
    OR COALESCE(
        json_type(stream.value, '$.frame_rate_mode')
            NOT IN ('null', 'text'),
        1
    )
    OR COALESCE(
        json_type(stream.value, '$.boundary_resolution_seconds')
            NOT IN ('null', 'integer', 'real'),
        1
    )
    OR COALESCE(
        json_type(stream.value, '$.first_pts_seconds')
            NOT IN ('null', 'integer', 'real'),
        1
    )
    OR COALESCE(
        json_type(stream.value, '$.last_pts_seconds')
            NOT IN ('null', 'integer', 'real'),
        1
    )
    OR COALESCE(
        json_type(stream.value, '$.sample_rate_hz')
            NOT IN ('null', 'integer'),
        1
    )
    OR json_type(stream.value, '$.limitations') IS NOT 'array'
    OR EXISTS (
        SELECT 1 FROM json_each(stream.value, '$.limitations')
        WHERE json_type(value) IS NOT 'text'
    )
"""

_V1_BAD_STREAMS = f"""
    EXISTS (
        SELECT 1
        FROM json_each(NEW.temporal_scope_json, '$.streams') AS stream
        WHERE json_type(stream.value) IS NOT 'object'
           OR (SELECT count(*) FROM json_each(stream.value)) <> 9
           OR EXISTS (
               SELECT 1 FROM json_each(stream.value)
               WHERE key NOT IN ({_STREAM_KEYS})
           )
           OR json_type(stream.value, '$.coverage') IS NOT 'object'
           OR (SELECT count(*) FROM json_each(stream.value, '$.coverage')) <> 2
           OR EXISTS (
               SELECT 1 FROM json_each(stream.value, '$.coverage')
               WHERE key NOT IN ({_INTERVAL_KEYS})
           )
           OR COALESCE(
               json_type(stream.value, '$.coverage.start_seconds')
                   NOT IN ('integer', 'real'),
               1
           )
           OR COALESCE(
               json_type(stream.value, '$.coverage.end_seconds')
                   NOT IN ('integer', 'real'),
               1
           )
           {_BAD_STREAM_METADATA}
    )
"""

_V2_BAD_STREAMS = f"""
    EXISTS (
        SELECT 1
        FROM json_each(NEW.temporal_scope_json, '$.streams') AS stream
        WHERE json_type(stream.value) IS NOT 'object'
           OR (SELECT count(*) FROM json_each(stream.value)) <> 9
           OR EXISTS (
               SELECT 1 FROM json_each(stream.value)
               WHERE key NOT IN (
                   'coverage_intervals', 'method', 'measured',
                   'frame_rate_mode', 'boundary_resolution_seconds',
                   'first_pts_seconds', 'last_pts_seconds',
                   'sample_rate_hz', 'limitations'
               )
           )
           OR json_type(stream.value, '$.coverage_intervals') IS NOT 'array'
           OR json_array_length(stream.value, '$.coverage_intervals') < 1
           OR (
               json_type(stream.value, '$.measured') IS 'false'
               AND json_array_length(stream.value, '$.coverage_intervals') > 0
           )
           OR EXISTS (
               SELECT 1
               FROM json_each(stream.value, '$.coverage_intervals')
                    AS interval_item
               WHERE json_type(interval_item.value) IS NOT 'object'
                  OR (SELECT count(*) FROM json_each(interval_item.value)) <> 2
                  OR EXISTS (
                      SELECT 1 FROM json_each(interval_item.value)
                      WHERE key NOT IN ({_INTERVAL_KEYS})
                  )
                  OR COALESCE(
                      json_type(interval_item.value, '$.start_seconds')
                          NOT IN ('integer', 'real'),
                      1
                  )
                  OR COALESCE(
                      json_type(interval_item.value, '$.end_seconds')
                          NOT IN ('integer', 'real'),
                      1
                  )
           )
           {_BAD_STREAM_METADATA}
    )
"""

_INVALID_SCOPE = f"""
    NEW.temporal_scope_json IS NULL
    OR json_valid(NEW.temporal_scope_json) <> 1
    OR json_type(NEW.temporal_scope_json) IS NOT 'object'
    OR (SELECT count(*) FROM json_each(NEW.temporal_scope_json)) <> 8
    OR EXISTS (
        SELECT 1 FROM json_each(NEW.temporal_scope_json)
        WHERE key NOT IN ({_ROOT_KEYS})
    )
    OR json_type(NEW.temporal_scope_json, '$.schema_version') IS NOT 'integer'
    OR json_extract(NEW.temporal_scope_json, '$.schema_version') NOT IN (1, 2)
    OR json_type(NEW.temporal_scope_json, '$.scope_kind') IS NOT 'text'
    OR json_extract(NEW.temporal_scope_json, '$.scope_kind') IS NOT NEW.scope_kind
    OR json_type(NEW.temporal_scope_json, '$.timebase') IS NOT 'text'
    OR json_type(NEW.temporal_scope_json, '$.clock_origin') IS NOT 'text'
    OR COALESCE(
        json_type(NEW.temporal_scope_json, '$.source_duration_seconds')
            NOT IN ('integer', 'real'),
        1
    )
    OR COALESCE(
        json_type(NEW.temporal_scope_json, '$.processed_duration_seconds')
            NOT IN ('integer', 'real'),
        1
    )
    OR json_type(NEW.temporal_scope_json, '$.requested') IS NOT 'object'
    OR (SELECT count(*) FROM json_each(
        NEW.temporal_scope_json, '$.requested'
    )) <> 2
    OR EXISTS (
        SELECT 1 FROM json_each(NEW.temporal_scope_json, '$.requested')
        WHERE key NOT IN ({_INTERVAL_KEYS})
    )
    OR COALESCE(
        json_type(NEW.temporal_scope_json, '$.requested.start_seconds')
            NOT IN ('integer', 'real'),
        1
    )
    OR COALESCE(
        json_type(NEW.temporal_scope_json, '$.requested.end_seconds')
            NOT IN ('integer', 'real'),
        1
    )
    OR json_type(NEW.temporal_scope_json, '$.streams') IS NOT 'object'
    OR (SELECT count(*) FROM json_each(
        NEW.temporal_scope_json, '$.streams'
    )) NOT IN (1, 2)
    OR NOT EXISTS (
        SELECT 1 FROM json_each(NEW.temporal_scope_json, '$.streams')
        WHERE key = 'video'
    )
    OR EXISTS (
        SELECT 1 FROM json_each(NEW.temporal_scope_json, '$.streams')
        WHERE key NOT IN ('audio', 'video')
    )
    OR (
        json_extract(NEW.temporal_scope_json, '$.schema_version') = 1
        AND {_V1_BAD_STREAMS}
    )
    OR (
        json_extract(NEW.temporal_scope_json, '$.schema_version') = 2
        AND {_V2_BAD_STREAMS}
    )
"""

_STATEMENTS = (
    "DROP TRIGGER analysis_snapshots_temporal_scope_insert_guard",
    "DROP TRIGGER analysis_snapshots_temporal_scope_update_guard",
    f"""
    CREATE TRIGGER analysis_snapshots_temporal_scope_insert_guard
    BEFORE INSERT ON analysis_snapshots
    WHEN
        (NEW.scope_kind = 'unknown' AND NEW.temporal_scope_json IS NOT NULL)
        OR
        (NEW.scope_kind IN ('full', 'partial') AND ({_INVALID_SCOPE}))
    BEGIN
        SELECT RAISE(ABORT, 'invalid temporal scope metadata');
    END
    """,
    f"""
    CREATE TRIGGER analysis_snapshots_temporal_scope_update_guard
    BEFORE UPDATE OF scope_kind, temporal_scope_json ON analysis_snapshots
    WHEN
        (NEW.scope_kind = 'unknown' AND NEW.temporal_scope_json IS NOT NULL)
        OR
        (NEW.scope_kind IN ('full', 'partial') AND ({_INVALID_SCOPE}))
    BEGIN
        SELECT RAISE(ABORT, 'invalid temporal scope metadata');
    END
    """,
)


def checksum() -> str:
    """Stable checksum used to detect edits to an already-applied migration."""
    payload = "\n".join(statement.strip() for statement in _STATEMENTS).encode()
    return hashlib.sha256(payload).hexdigest()


def upgrade(connection: sqlite3.Connection) -> None:
    for statement in _STATEMENTS:
        connection.execute(statement)
