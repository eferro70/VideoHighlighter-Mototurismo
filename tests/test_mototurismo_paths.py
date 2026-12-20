from __future__ import annotations

from pathlib import Path

from modules.mototurismo.library.paths import database_path


def test_linux_default_uses_xdg_data_home(monkeypatch, tmp_path):
    root = tmp_path / "xdg"
    monkeypatch.setattr("modules.mototurismo.library.paths.sys.platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(root))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    assert database_path() == root / "VideoHighlighter-Mototurismo" / "library.sqlite3"


def test_linux_default_falls_back_to_local_share(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr("modules.mototurismo.library.paths.sys.platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", "relative/path")
    monkeypatch.setenv("HOME", str(home))

    assert database_path() == (
        home / ".local" / "share" / "VideoHighlighter-Mototurismo"
        / "library.sqlite3"
    )


def test_macos_uses_application_support(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setattr("modules.mototurismo.library.paths.sys.platform", "darwin")
    monkeypatch.setenv("HOME", str(home))

    assert database_path() == (
        home / "Library" / "Application Support"
        / "VideoHighlighter-Mototurismo" / "library.sqlite3"
    )


def test_windows_uses_local_app_data(monkeypatch, tmp_path):
    root = tmp_path / "local-app-data"
    monkeypatch.setattr("modules.mototurismo.library.paths.sys.platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(root))

    assert database_path() == root / "VideoHighlighter-Mototurismo" / "library.sqlite3"


def test_database_path_is_injectable_and_absolute(tmp_path):
    target = database_path(tmp_path / "custom" / "library.sqlite3")

    assert target.is_absolute()
    assert target == Path(tmp_path / "custom" / "library.sqlite3")


def test_explicit_database_path_expands_home_and_normalizes_parent_components(
    monkeypatch, tmp_path
):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))

    assert database_path("~/data/../library.sqlite3") == home / "library.sqlite3"
