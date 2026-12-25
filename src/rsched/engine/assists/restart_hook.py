"""The `restart` hook point's FIRE SITE: the daemon is exiting under live runs.

The only point fired from outside a run, since the party that knows is the one going down. No loop
is left to ask, so each run's own files are read and what fires is appended to its routine's
`state/notes.md`, for whichever leg reads that next. The boot's own resume note reaches only a run
it RE-OPENS; this reaches the rest. Best-effort throughout: a diagnostic written on the way out may
never delay or fail the shutdown it describes.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rsched.config.routine import load_routine
from rsched.core.paths import read_json
from rsched.engine.memory import notes
from rsched.library import assists as lib
from rsched.reminders import assist_stats

from . import points
from .assist import rendered_line
from .predicates import Situation, satisfied

log = logging.getLogger("rsched.engine.assists.restart_hook")

#: The source each line's stamp names: a reader must be able to tell a hook's line from the run's.
SOURCE = "hook restart"


@dataclass(frozen=True)
class _Dir:
    """`notes.append_line` resolves the file under `ctx.routine.dir`."""

    dir: Path


@dataclass(frozen=True)
class _Target:
    """What `notes.append_line` reads of a run context, and nothing else. `job_dir` is None
    because an open task cannot be read from outside its run: the line lands in the routine's
    own notes.
    """

    routine: _Dir
    run_ts: str
    turn: int
    phase: str = "restart"
    job_dir: None = None


def _for_run(server: Any, run: Any, reason: str) -> int:
    """Fire the point for ONE live run; the number of lines written."""
    run_dir = Path(run.run_dir)
    raw = read_json(run_dir / "status.json")
    status = raw if isinstance(raw, dict) else {}
    cfg, _ = load_routine(run_dir.parent.parent)
    if cfg is None:
        return 0
    situation = Situation(loop=None, restart={"state": status.get("state", "unknown"),
                                              "reason": reason, "run_id": run.run_id})
    fired = points.firing(
        points.for_moment("restart"),
        [a for a in lib.for_rules(server.rules_home, list(cfg.rules or []))
         if a.moment == "restart"],
        lambda a: satisfied(a, situation), payload=lambda a: a.payload)
    target = _Target(routine=_Dir(dir=cfg.dir), run_ts=str(run.run_ts),
                     turn=int(status.get("turn") or 0))
    for assist in fired:
        notes.append_line(target, rendered_line(assist), source=SOURCE)
        assist_stats.record_fire(cfg.dir, assist)
    return len(fired)


def at_daemon_exit(server: Any, runs: Iterable[Any], reason: str) -> int:
    """Fire the `restart` point for every run still live at the exit; lines written.

    `runs` are the runner's own active runs, not a scan of disk: the runner knows which engines
    this exit takes down with it, and a status file can lag by a turn.
    """
    written = 0
    for run in list(runs):
        try:
            written += _for_run(server, run, reason)
        except Exception as exc:    # one run's broken state must not cost the others their line
            log.warning("restart hook skipped %s: %s", getattr(run, "run_id", "?"), exc)
    if written:
        log.warning("restart hook: %d note line(s) written for the next leg", written)
    return written
