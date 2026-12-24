"""The dashboard week strip: every scheduled routine's fire times enumerated over the
coming days (`firetimes`, each routine's own tz). A day of back-fill lets the client render
"earlier today" in its own timezone; a per-routine cap bounds every-minute crons.

Scheduled LANES (D71) fire here too: a member of a lane WITH a cron never fires on its
own — the daemon suppresses its cron — so its vestigial `fires` are withheld (rendering
them would draw runs that never happen, R313) and the lane's own cron rides out under the
response's `lanes` key instead, for the client to draw as one chained row.

The lane is the ONLY grouping this endpoint knows: a shared store is shared files and nothing
on a clock; tags fire nothing at all (docs/lanes-tags.md).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.config.timezone import server_tz
from rsched.fleet import lanes
from rsched.readmodels import scheduleparity
from rsched.runs import registry
from rsched.scheduling import firetimes, schedule_once, scheduleproj

from .routines_common import _info

router = APIRouter(tags=["schedule"])

MAX_FIRES = 400  # per routine — hourly is ~192 with back-fill; denser crons truncate


@router.get("/schedule/week")
def schedule_week(request: Request, days: int = 7) -> dict:
    """Fire times for every enabled routine from a day ago to `days` (1-14) ahead:
    {start, days, routines: [{slug, fires: [iso…], one_shots: [iso…], truncated}],
    lanes: [{id, name, fires: [iso…], truncated}]}.
    `fires` are recurring cron fires; `one_shots` are armed schedule-once fires in the
    window (the client renders them as distinct points). A routine with only a one-shot
    armed and no cron still appears. A member of a scheduled LANE contributes no `fires`
    of its own (its cron is daemon-suppressed, D71); the lane's fires are listed under
    `lanes` — paused lanes omitted, exactly as they are skipped by the fire loop.

    `one_shots` come from the HOOK STREAM's fold (D152's last step, the "replace" half of
    *wrap first, replace last*), with the spool filling anything the fold cannot see and the
    disagreement filed: no reading here can lose an armed one-shot
    (`readmodels/scheduleparity.py`). What FIRES is still the spool — the daemon consumes the
    request file, and that consumption is what makes a one-shot non-repeating.
    """
    days = max(1, min(days, 14))
    now = datetime.now(UTC)
    start, end = now - timedelta(days=1), now + timedelta(days=days)
    server = request.app.state.server
    home = server.routines_home
    suppressed = lanes.scheduled_member_slugs(home)
    enabled = [info.cfg for info in registry.scan(server).values() if info.cfg.enabled]
    # The hook stream's fold is the reading served here (D152's read switch), with the spool
    # as a floor under it: a request the fold cannot see is served anyway and the divergence
    # filed, so this route cannot lose a one-shot (readmodels/scheduleparity.py).
    one_shot_rows = scheduleparity.week_one_shots(server, [cfg.slug for cfg in enabled],
                                                  start, end)
    routines = []
    for cfg in enabled:
        fires = [] if cfg.slug in suppressed else _cron_fires(cfg.cron, cfg.tz, start, end)
        one_shots = one_shot_rows.get(cfg.slug, [])
        if fires or one_shots:
            routines.append({"slug": cfg.slug, "fires": fires, "one_shots": one_shots,
                             "truncated": len(fires) >= MAX_FIRES})
    lane_rows = []
    for lane in lanes.list_lanes(home):
        if not lane["cron"] or lane["paused"]:
            continue  # unscheduled / paused lanes never auto-fire — nothing to draw
        fires = _cron_fires(lane["cron"], lane.get("tz") or server_tz(), start, end)
        if fires:
            lane_rows.append({"id": lane["id"], "name": lane["name"], "fires": fires,
                              "truncated": len(fires) >= MAX_FIRES})
    return {"start": now.isoformat(), "days": days, "routines": routines,
            "lanes": lane_rows}


def _cron_fires(cron: str, tz: str, start: datetime, end: datetime) -> list[str]:
    """Enumerate `cron` in `tz` over [start, end): ISO strings, capped at MAX_FIRES — read
    through `firetimes`, the scheduler's own fire math, so the strip draws what fires (a fixed
    time the clock repeats when daylight saving ends is drawn once). A broken cron/tz yields
    [] — it already surfaces as a routine/lane problem.
    """
    if not cron:
        return []
    fires: list[str] = []
    try:
        for t in firetimes.iter_fires(cron, tz, start):
            if t >= end or len(fires) >= MAX_FIRES:
                break
            fires.append(t.isoformat())
    except (ValueError, KeyError):   # a bad cron (CroniterError) or zone (ZoneInfoNotFoundError)
        return []
    return fires


# -- one-shot time triggers (the routine page's Schedule-once card) -----------------------
# The web layer only RECORDS a request in the spool (rsched.scheduling.schedule_once); the daemon's
# OneShotManager fires it once then consumes it. This is the user/UI arming path — a routine
# arms via the gated `schedule_run` action. Both write the same spool.


class ScheduleOnceCreate(BaseModel):
    fire_at: str
    reason: str = ""


@router.post("/routines/{slug}/schedule-once", status_code=201)
def arm_schedule_once(request: Request, slug: str, body: ScheduleOnceCreate) -> dict:
    """Arm a one-shot future run of the routine. 404 unknown routine, 422 bad fire_at."""
    server = request.app.state.server
    _info(request, slug)
    try:
        fire_at = schedule_once.parse_fire_at(body.fire_at)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    rec = schedule_once.arm(server.routines_home, slug, fire_at=fire_at,
                            reason=body.reason, requested_by="ui")
    # D152 gap 5: the one-shot is also a `schedule`-triggered HOOK, so "what will fire later"
    # is answerable from the hook stream instead of only from this spool. The spool stays the
    # source — it is what the daemon reads and what consumption guarantees — so this row is
    # best-effort and can never stop a one-shot being armed (scheduling/scheduleproj.py).
    scheduleproj.record_armed(server.routines_home, rec, slug)
    return {"ok": True, "one_shot": rec}


@router.get("/routines/{slug}/schedule-once")
def list_schedule_once(request: Request, slug: str) -> dict:
    """The armed one-shots + the daemon fire ledger for the routine page card."""
    _info(request, slug)
    return schedule_once.describe(request.app.state.server.routines_home, slug)


@router.delete("/routines/{slug}/schedule-once/{req_id}")
def cancel_schedule_once(request: Request, slug: str, req_id: str) -> dict:
    """Cancel one armed one-shot by id (delete its request file). 404 if it is not armed."""
    server = request.app.state.server
    if schedule_once.cancel(server.routines_home, slug, req_id) == 0:
        raise HTTPException(404, f"no armed one-shot {req_id!r} on {slug!r}")
    scheduleproj.record_event(server.routines_home, hook_id=req_id, event="cancelled",
                              detail=f"cancelled from the routine page ({slug})")
    return {"ok": True, "cancelled": 1}
