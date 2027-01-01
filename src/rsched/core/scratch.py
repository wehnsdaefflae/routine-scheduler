"""A RUN'S SCRATCH FOLDER: where its commands keep temporary files, `.scratch/<token>/` in the
home its routine lies in.

It is there, and not in the host's `/tmp`, for two reasons. The host's `/tmp` may be kept in
memory, where a large file is charged to the daemon and ends every run. And a folder of one run
can be removed when that run is over, which a shared one cannot.

The path is SHORT on purpose, and a token, not the routine's and the run's names: a program that
puts a socket in its temporary folder has about a hundred characters for the whole path, and a
browser gives up where it is longer. The token is a digest of the two names, so the same run
finds the same folder in every leg.

`entered` is the whole switch: while it is open the engine process and every command it starts
have the folder as their `TMPDIR`, and a jail composed meanwhile opens it in place of `/tmp`
(`sandbox.toolchain`). Nothing is kept for good: a finished run's folder is removed at once, any
other ending leaves it for a resume to find, and `overdue` names the ones nobody came back for.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

SCRATCH_DIR = ".scratch"
#: How long the folder of a run that did not finish is kept after its last leg began: long
#: enough for a person to answer and for a retry, short enough that a dead run holds no disk.
KEPT_S = 24 * 3600
#: The variables a program reads its temporary directory from, in the order Python asks them.
VARS = ("TMPDIR", "TEMP", "TMP")
#: The token's length. Twelve hex digits keep two runs of one home apart, and the whole path
#: under fifty characters in a home of ordinary depth.
_TOKEN = 12

_current: Path | None = None


def folder(routine_dir: Path, run_ts: str) -> Path:
    """Where the run `run_ts` of the routine at `routine_dir` keeps temporary files."""
    token = hashlib.sha256(f"{routine_dir.name}/{run_ts}".encode()).hexdigest()[:_TOKEN]
    return routine_dir.parent / SCRATCH_DIR / token


def current() -> Path | None:
    """The scratch folder this process is working in, None outside a run."""
    return _current


@contextlib.contextmanager
def entered(routine_dir: Path, run_ts: str) -> Iterator[Path]:
    """The run's scratch folder, made and in force for this process and all it starts. What was
    in force before comes back afterwards, so one process can hold a run after another.

    A routine that may write its whole home can replace either level with a link, so a link
    found there is removed and never followed. The folder's time is set to now: it is what
    `overdue` counts from.
    """
    global _current
    made = folder(routine_dir, run_ts)
    for level in (made.parent, made):
        if level.is_symlink():
            level.unlink()
        level.mkdir(parents=True, exist_ok=True)
    os.utime(made)
    before = (_current, tempfile.tempdir, {name: os.environ.get(name) for name in VARS})
    _current, tempfile.tempdir = made, str(made)
    os.environ.update(dict.fromkeys(VARS, str(made)))
    try:
        yield made
    finally:
        _current, tempfile.tempdir, variables = before
        for name, value in variables.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def remove(routine_dir: Path, run_ts: str) -> None:
    """Remove the scratch folder of one run (`discard`)."""
    discard(folder(routine_dir, run_ts))


def discard(made: Path) -> None:
    """Remove one scratch folder. Total: a folder that is gone, or that a process is still
    writing, costs nothing here, and a link in its place is removed without being followed.
    """
    if made.is_symlink():
        made.unlink(missing_ok=True)
    else:
        shutil.rmtree(made, ignore_errors=True)


def overdue(home: Path, *, active: frozenset[Path]) -> list[Path]:
    """The scratch folders in `home` to remove now: each that no run in `active` works in and
    that is older than `KEPT_S`. None for a home that has no scratch or cannot be listed.
    """
    now = time.time()
    try:
        return sorted(entry for entry in (home / SCRATCH_DIR).iterdir()
                      if entry not in active and now - entry.lstat().st_mtime > KEPT_S)
    except OSError:
        return []
