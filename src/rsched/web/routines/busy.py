"""What a web edit does while a run is active: refuse it, or hold it until the run ends.

An edit a live run would overwrite or could not survive is refused (`guard_not_active`); one that
can simply wait is queued and replayed at run end (`queue_or_apply`). Config edits need neither —
they land at once and the run is told (`config_write`). Serves routines and conversations alike.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import FastAPI, HTTPException, Request

from rsched.daemon import active_runs
from rsched.runs import registry
from rsched.settings import pending_edits


def run_is_active(app: FastAPI, info: registry.RoutineInfo) -> bool:
    """Is a run of this routine or conversation live — by its own status, or in the runner?

    The runner keys its map by (home, slug), so the home is read off the directory: a routine and
    a conversation may share a slug.
    """
    home = active_runs.home_of(app.state.server, info.cfg.dir)
    return bool(info.active_run or app.state.runner.is_active(home, info.slug))


def guard_not_active(request: Request, info: registry.RoutineInfo,
                     noun: str = "routine") -> None:
    """409 while a run is active."""
    if run_is_active(request.app, info):
        raise HTTPException(409, f"{noun} {info.slug!r} is busy (a run is active) "
                                 "— try again after it ends")


def queue_or_apply(request: Request, info: registry.RoutineInfo, kind: str,
                   payload: dict, apply_now: Callable[[], dict]) -> dict:
    """The result of `apply_now()` when no run is active; otherwise the edit is held in the
    durable pending-edit spool and `{ok, queued: true, …}` says so.

    `kind`/`payload` are the spool's record: plain JSON data, because the daemon replays it with
    no request in hand. `apply_now` must have the same effect that replay will.
    """
    if not run_is_active(request.app, info):
        return apply_now()
    home = request.app.state.server.routines_home
    if pending_edits.pending_count(home, info.slug) >= pending_edits.MAX_PENDING_EDITS:
        raise HTTPException(429, f"{info.slug!r} already has "
                                 f"{pending_edits.MAX_PENDING_EDITS} edits queued for run "
                                 "end — wait for the active run to finish")
    pending_edits.queue(home, info.slug, kind, payload)
    return {"ok": True, "queued": True,
            "pending": pending_edits.pending_count(home, info.slug),
            "detail": "a run is active — this edit is queued and applied when the run ends"}
