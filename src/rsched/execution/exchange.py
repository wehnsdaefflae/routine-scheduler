"""The folder through which the engine and one command hand each other a file: `.exchange/` in the
routine's directory.

It is there, not in `/tmp`, because a command in the virtual machine has a `/tmp` of its own and
sees of the host's files only the routine's folders. The jail opens a routine's entries as they are
when a command is composed, so the folder is made before that. Commands can write in it, and a child
run's can replace it, so nothing here follows a link one may have left.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

from rsched.core.paths import ensure_gitignored

EXCHANGE_DIR = ".exchange"
#: Older than any command may run: what is left of one whose engine was killed.
_STALE_S = 24 * 3600


@contextlib.contextmanager
def folder(routine_dir: Path, name: str) -> Iterator[Path]:
    """A fresh folder one command may read and write, removed afterwards."""
    base = routine_dir / EXCHANGE_DIR
    ensure_gitignored(routine_dir, EXCHANGE_DIR, "files the engine and one command hand over")
    if base.is_symlink():
        base.unlink()
    base.mkdir(parents=True, exist_ok=True)
    _sweep(base)
    made = Path(tempfile.mkdtemp(prefix=f"{name}-", dir=base))
    try:
        yield made
    finally:
        shutil.rmtree(made, ignore_errors=True)


def _sweep(base: Path) -> None:
    """Remove what a killed engine left behind."""
    stale = time.time() - _STALE_S
    with contextlib.suppress(OSError):
        held = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for name in os.listdir(held):  # noqa: PTH208 — by descriptor: a path could lead elsewhere by now
                if os.stat(name, dir_fd=held, follow_symlinks=False).st_mtime < stale:
                    shutil.rmtree(name, ignore_errors=True, dir_fd=held)
        finally:
            os.close(held)
