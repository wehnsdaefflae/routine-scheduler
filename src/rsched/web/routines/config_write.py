"""How a web edit of a routine's config lands on disk: written, committed, recorded, rescanned,
and announced to a live run.

These functions take the app or the server rather than a request, because the background drains
(`web/autoapply_drain.py`, `web/held_accepts.py`) land edits through them with no request in hand.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI

from rsched.config import ServerConfig, changelog
from rsched.core.paths import atomic_write_yaml, read_yaml
from rsched.git import libgit
from rsched.runs import registry

from .live_signal import signal_config_change

#: What a web-side edit writes: the routine's config and its recipe tuning, nothing else.
CONFIG_FILES = ("routine.yaml", "tuning.yaml")


def commit_config(server: ServerConfig, routine_dir: Path, message: str) -> None:
    """Commit `CONFIG_FILES`, and only those, under the per-repo lock the engine's autocommit
    takes. A live run's own files are its autocommit's: swept in here they would ride a config
    message past the autocommit's size ceiling. A failed commit is filed in the health stream.
    """
    paths = [name for name in CONFIG_FILES if (routine_dir / name).exists()]
    if not (routine_dir / ".git").exists() or not paths:
        return
    libgit.commit(routine_dir, message, routines_home=server.routines_home,
                  paths=paths, only=True)


def write_routine_config(app: FastAPI, info: registry.RoutineInfo, raw: dict, *,
                         message: str, fields: list[str],
                         values: dict | None = None) -> bool:
    """Replace a routine's `routine.yaml` with `raw`, and do everything that owes: commit it,
    record the before and after of `fields`, rescan the fire table, tell a live run. Returns
    whether a live run was told.

    `raw` must not have reached the file yet: the record's "before" is read from it here.
    `values` is what `signal_config_change` sends; an edit no live run can adopt sends none.
    """
    server = app.state.server
    path = info.cfg.dir / "routine.yaml"
    before = read_yaml(path, {})
    atomic_write_yaml(path, raw)
    commit_config(server, info.cfg.dir, message)
    changelog.record(server.routines_home, info.slug, fields=fields,
                     before=before, after=raw, via=message, message=message)
    app.state.scheduler.rescan()
    return signal_config_change(info, fields, values or {})
