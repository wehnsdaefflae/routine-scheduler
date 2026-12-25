"""The two answers to a retirement card: a routine whose finish line is reached stays off, or
goes back on the schedule.

The routine stopped firing by itself, because retirement is DERIVED from its finish line
(`registry.RoutineInfo.retired`). So confirming makes that permanent in config, and declining
has to change the finish line — dropping the card alone would leave the routine unscheduled
with nothing left on the page to act on.
"""

from __future__ import annotations

from fastapi import HTTPException, Request

from rsched.runs import finishline
from rsched.settings.patchmodels import RoutinePatch
from rsched.web.routines.lookup import server_of
from rsched.web.routines.patch import patch_routine


def confirm(request: Request, rec: dict) -> dict:
    """Write `enabled: false` through the one config writer. The routine's lane and shared
    stores are left as they are: a lane skips a retired member without failing, and reopening
    the finish line later needs its roots.
    """
    slug = str(rec.get("routine") or "")
    out = patch_routine(request, slug, RoutinePatch(enabled=False))
    return {"retired": slug, "updated": out.get("updated", [])}


def decline(request: Request, rec: dict) -> list[str]:
    """Reopen the finish line and rebuild the fire table; the outcomes reopened. A line the
    CALENDAR reached is refused (409): its date still stands, so the card would only come back.
    """
    routine_dir = server_of(request).routines_home / str(rec.get("routine") or "")
    if not (routine_dir / "routine.yaml").is_file():
        return []
    if why := finishline.reached_by_calendar(finishline.load(routine_dir)):
        raise HTTPException(409, f"this finish line was reached by the calendar ({why}) "
                                 "— change its date in the routine's Goal settings, or "
                                 "retire it")
    reopened = finishline.reopen(routine_dir)
    request.app.state.scheduler.rescan()
    return reopened
