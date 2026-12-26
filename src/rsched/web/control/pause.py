"""Set and lift the global scheduling pause (`scheduling/pause.py` says what it holds).

Lifting it makes nothing up: a fire the pause skipped is gone, and the next one is on the subject's
own schedule. Do not add a catch-up here.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request

from rsched.config import ServerConfig
from rsched.daemon.runner import Runner
from rsched.runs import registry
from rsched.scheduling import pause as pause_ctl
from rsched.web.routines.live_signal import merge_control

router = APIRouter()


@router.post("/settings/pause")
def pause_scheduling(request: Request) -> dict:
    """Pause, and hold the routine runs active at this click. A pause a drain holds becomes the
    operator's, so no drain lifts it. A run started by hand later is his override and is not held.
    """
    server = request.app.state.server
    pause_ctl.set_paused(server, True)
    for run_dir in _active_routine_runs(server, request.app.state.runner):
        merge_control(run_dir, {"scheduling_pause": pause_ctl.generation(server)})
    return {"ok": True, "paused": True}


@router.delete("/settings/pause")
def resume_scheduling(request: Request) -> dict:
    """Lift the pause, a drain's included: a drain still waiting then gives up."""
    pause_ctl.set_paused(request.app.state.server, False)
    return {"ok": True, "paused": False}


def _active_routine_runs(server: ServerConfig, runner: Runner) -> set[Path]:
    """The run dir of every active routine run; its children read the same control file.

    Two sources, because neither has them all: the disk knows a run the daemon does not own, and
    the runner one that has written no status yet.
    """
    on_disk = {run.dir for info in registry.scan(server).values()
               for run in info.runs if run.state in registry.ACTIVE_STATES}
    owned = {run.run_dir for (home, _slug), run in tuple(runner.active.items())
             if home == "routines"}
    return on_disk | owned
