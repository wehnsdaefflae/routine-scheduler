"""Telling "nothing there" from "not allowed to look". The scheduler's readers run in the daemon,
which may read everything, and take an unreadable file for an empty one; in a script's jail that
would be a wrong answer.
"""

from __future__ import annotations

import os
from pathlib import Path


def readable(path: Path) -> bool:
    """Can this process read the file? True for one that does not exist: there is nothing to hide.

    It opens the file, because Landlock does not answer `os.access`.
    """
    try:
        with path.open("rb"):
            return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _refuse(path: Path) -> PermissionError:
    return PermissionError(f"{path} exists but this script may not read it — the routine needs "
                           "a read root covering it")


def require_readable(path: Path) -> None:
    """Raise PermissionError for a file that exists and this script may not read."""
    if not readable(path):
        raise _refuse(path)


def require_listable(folder: Path) -> None:
    """Raise PermissionError for a folder that exists and this script may not list."""
    try:
        os.scandir(folder).close()
    except (FileNotFoundError, NotADirectoryError):
        return
    except OSError as exc:
        raise _refuse(folder) from exc
