"""Regression tests for config persistence isolation and no-op skipping."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from modules.system import app_paths
import sidecar.server as sidecar_server


def test_vh_config_path_overrides_default_and_validates(tmp_path, monkeypatch):
    monkeypatch.delenv("VH_CONFIG_PATH", raising=False)
    default_path = Path(app_paths.config_path())
    assert default_path.name == "config.yaml"

    target = tmp_path / "isolated-config.yaml"
    monkeypatch.setenv("VH_CONFIG_PATH", str(target))
    assert Path(app_paths.config_path()) == target.resolve()

    for bad in ("", "   ", "relative/config.yaml", str(tmp_path)):
        monkeypatch.setenv("VH_CONFIG_PATH", bad)
        with pytest.raises(ValueError):
            app_paths.config_path()


def test_post_config_equivalent_skips_rewrite_and_preserves_comments(
    tmp_path, monkeypatch
):
    cfg_file = tmp_path / "config.yaml"
    original_text = (
        "highlights:\n"
        "  clip_time: 10\n"
        "transcript:\n"
        "  # Preserve this comment on no-op requests\n"
        "  enabled: false\n"
        "  event_rules: {}\n"
    )
    cfg_file.write_text(original_text, encoding="utf-8")
    os.utime(cfg_file, (1_700_000_000, 1_700_000_000))
    before_stat = cfg_file.stat()

    monkeypatch.setenv("VH_CONFIG_PATH", str(cfg_file))

    loaded = asyncio.run(sidecar_server.get_config())
    assert loaded["ok"] is True
    assert loaded["config"]["highlights"]["clip_time"] == 10

    result = asyncio.run(
        sidecar_server.save_config(
            sidecar_server.ConfigRequest(
                config={
                    "highlights": {"clip_time": 10},
                    "transcript": {"enabled": False, "event_rules": {}},
                }
            )
        )
    )
    assert result == {"ok": True, "path": str(cfg_file.resolve())}
    assert cfg_file.read_text(encoding="utf-8") == original_text
    assert cfg_file.stat().st_mtime_ns == before_stat.st_mtime_ns


def test_post_config_writes_real_changes_and_distinguishes_bool_from_int(
    tmp_path, monkeypatch
):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        "highlights:\n  clip_time: 10\ntranscript:\n  enabled: false\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("VH_CONFIG_PATH", str(cfg_file))

    updated = asyncio.run(
        sidecar_server.save_config(
            sidecar_server.ConfigRequest(config={"highlights": {"clip_time": 15}})
        )
    )
    assert updated["ok"] is True

    reloaded = asyncio.run(sidecar_server.get_config())
    assert reloaded["config"]["highlights"]["clip_time"] == 15
    assert reloaded["config"]["transcript"]["enabled"] is False

    # bool False vs int 0 must be treated as a real change.
    bool_to_int = asyncio.run(
        sidecar_server.save_config(
            sidecar_server.ConfigRequest(config={"transcript": {"enabled": 0}})
        )
    )
    assert bool_to_int["ok"] is True
    assert asyncio.run(sidecar_server.get_config())["config"]["transcript"]["enabled"] == 0
