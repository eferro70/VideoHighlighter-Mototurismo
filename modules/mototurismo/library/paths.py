"""Durable user-data paths for the Mototurismo library."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIRECTORY = "VideoHighlighter-Mototurismo"
DATABASE_FILENAME = "library.sqlite3"


def database_path(path: str | os.PathLike[str] | None = None) -> Path:
    """Return the database file path without creating directories.

    An explicit path is intended for tests, portable tooling, and callers that
    own their storage location. The default is always a per-user data directory,
    never the project root or current working directory.
    """
    if path is not None:
        return Path(path).expanduser().resolve()

    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            base = os.environ.get("APPDATA")
        root = Path(base).expanduser() if base else Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        xdg_data_home = os.environ.get("XDG_DATA_HOME")
        if xdg_data_home and Path(xdg_data_home).is_absolute():
            root = Path(xdg_data_home)
        else:
            root = Path.home() / ".local" / "share"

    return root / APP_DIRECTORY / DATABASE_FILENAME
