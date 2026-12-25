"""Starting a routine by hand, and archiving it.

Archiving is the one moment anything knows a routine is gone, so it takes along what the
scheduler holds about it and names what it cannot reach.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from rsched.config import RoutineConfig
from rsched.core.ids import now_iso, run_ts
from rsched.fleet import lanes
from rsched.secrets.store import drop_routine_secrets
from rsched.settings import pending_edits

from .busy import guard_not_active
from .lookup import routine_info, server_of

router = APIRouter(tags=["routines"])


class RunNow(BaseModel):
    """What the operator hands a run they start by hand: optionally, the one job it is for
    (`runs/brief.py`), which it then answers for instead of its recipe's Done when.
    """

    model_config = ConfigDict(extra="forbid")
    brief: str = Field(default="", max_length=300)


@router.post("/routines/{slug}/run")
async def run_now(request: Request, slug: str, body: RunNow | None = None) -> dict:
    info = routine_info(request, slug)
    if not info.cfg.enabled:
        raise HTTPException(409, f"routine {slug!r} is disabled — "
                            "choose a schedule before starting it")
    runner = request.app.state.runner
    run_id = await runner.fire(info.cfg, reason="manual", brief=(body or RunNow()).brief)
    if run_id is None:
        # name the ACTUAL blocker: an active run is only one of the reasons a fire is refused
        blocker = runner.fire_blocker(info.cfg)
        why = blocker[1] if blocker else "the run could not be started"
        raise HTTPException(409, f"could not start {slug!r}: {why}")
    return {"run_id": run_id}


#: Places a routine publishes to that OUTLIVE it, keyed by a marker in one of its own granted
#: roots; the locator is that root itself, so it names the real folder. `owner` is who CAN remove
#: the residue: an archived routine holds no write path any more, which leaves the operator.
EXTERNAL_SURFACES = (
    {"marker": "/srv/routine-web/sites/",
     "surface": "routine-web site",
     "owner": "the operator",
     "locator": "{root}",
     "note": "routine-web serves every folder present under its sites root, so the page "
             "stays reachable until that folder is removed"},
)


def external_residue(cfg: RoutineConfig) -> list[dict]:
    """What this routine published OUTSIDE the scheduler, which archiving cannot reach.

    Derived from the roots it was granted, so no routine has to declare it. A report, never an
    action: taking a page down is the operator's call. Empty means nothing was left behind.
    """
    roots = dict.fromkeys(str(r) for r in (*cfg.fs_read_roots, *cfg.fs_write_roots))
    return [{"surface": s["surface"],
             "owner": s["owner"],
             "locator": s["locator"].format(root=root),
             "note": s["note"]}
            for s in EXTERNAL_SURFACES
            for root in roots
            if s["marker"] in root]


def _leave_lanes(home: Path, slug: str) -> list[str]:
    """Drop an archived routine from every lane that holds it; the lane ids touched. Left in, a
    member with no routine behind it can halt the chain for every member after it.
    """
    touched = []
    for lane in lanes.list_lanes(home):
        members = [m for m in lane.get("members") or [] if m.get("slug") != slug]
        if len(members) != len(lane.get("members") or []):
            lanes.update(home, lane["id"], members=members)
            touched.append(lane["id"])
    return touched


@router.post("/routines/{slug}/archive")
def archive_routine(request: Request, slug: str) -> dict:
    """Move the routine's directory aside and release what is keyed by its slug. The answer names
    what was dropped and what stays published elsewhere.
    """
    info = routine_info(request, slug)
    guard_not_active(request, info)
    home = server_of(request).routines_home
    target = home / ".archive" / f"{slug}-{run_ts()}"
    target.parent.mkdir(parents=True, exist_ok=True)
    residue = external_residue(info.cfg)
    shutil.move(str(info.cfg.dir), str(target))
    # Its own secrets live under the config dir, where the move does not reach them: a later
    # routine reusing the slug would inherit live credentials.
    dropped = drop_routine_secrets(slug)
    lanes_left = _leave_lanes(home, slug)
    # a queued edit for a routine that no longer exists can only fail at replay
    shutil.rmtree(pending_edits.spool_dir(home, slug), ignore_errors=True)
    request.app.state.scheduler.rescan()
    return {"ok": True, "archived_to": str(target), "ts": now_iso(),
            "secrets_dropped": dropped, "lanes_left": lanes_left,
            "external_residue": residue}
