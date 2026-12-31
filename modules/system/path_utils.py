"""Path helpers for filesystem paths received from multiple operating systems."""
from __future__ import annotations

import ntpath
import os


def _is_windows_absolute(path: str) -> bool:
    return (
        len(path) >= 3
        and path[0].isalpha()
        and path[1] == ":"
        and path[2] in "\\/"
    ) or path.startswith("\\\\")


def normalize_qt_local_path(path: str) -> str:
    """Undo Qt's leading slash for a Windows drive URL on non-Windows hosts."""
    if (len(path) >= 4 and path[0] == "/" and path[1].isalpha()
            and path[2] == ":" and path[3] in "\\/"
            and not os.path.exists(path)):
        return path[1:]
    return path


def path_basename(path: str) -> str:
    """Return a filename using the path's own platform separator rules."""
    value = os.fspath(path)
    if _is_windows_absolute(value):
        return ntpath.basename(value.rstrip("\\/"))
    return os.path.basename(value)


def path_comparison_key(path: str) -> str:
    """Normalize absolute Windows paths even when running on a POSIX host."""
    value = os.fspath(path or "")
    if _is_windows_absolute(value):
        return ntpath.normcase(ntpath.normpath(value))
    return os.path.normcase(os.path.abspath(value))
