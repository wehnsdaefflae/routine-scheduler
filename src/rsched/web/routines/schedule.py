"""When routines fire: the dashboard's week strip, and the one-shot runs a person arms on a
routine's page.

A member of a scheduled LANE never fires on its own cron, so the strip leaves that cron out and
draws the lane's instead. A one-shot is recorded in the spool the daemon consumes
(`scheduling/schedule_once.py`) and mirrored to the hook stream, best-effort, so "what fires
later" can be answered there too.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.config.timezone import server_tz
from rsched.fleet import lanes
from rsched.readmodels.one_shots import week_one_shots
from rsched.runs import registry
from rsched.scheduling import firetimes, schedule_once, scheduleproj

from .lookup import routine_info, server_of

router = APIRouter(tags=["schedule"])

#: Per routine or lane; hourly fits with room to spare, denser crons truncate.
MAX_FIRES = 400


@router.get("/schedule/week")
def schedule_week(request: Request, days: int = 7) -> dict:
    """Fire times for every enabled routine from a day ago to `days` (1-14) ahead:
    {start, days, routines: [{slug, fires: [iso…], one_shots: [iso…], truncated}],
    lanes: [{id, name, fires: [iso…], truncated}]}.
    `fires` are recurring; `one_shots` are armed single runs. The day of back-fill lets the
    client draw "earlier today" in its own zone. A paused lane is omitted, as the fire loop
    skips it.
    """
    days = max(1, min(days, 14))
    now = datetime.now(UTC)
    start, end = now - timedelta(days=1), now + timedelta(days=days)
    server = server_of(request)
    home = server.routines_home
    suppressed = lanes.scheduled_member_slugs(home)
    enabled = [info.cfg for info in registry.scan(server).values() if info.cfg.enabled]
    one_shot_rows = week_one_shots(server, [cfg.slug for cfg in enabled], start, end)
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
            continue
        fires = _cron_fires(lane["cron"], lane.get("tz") or server_tz(), start, end)
        if fires:
            lane_rows.append({"id": lane["id"], "name": lane["name"], "fires": fires,
                              "truncated": len(fires) >= MAX_FIRES})
    return {"start": now.isoformat(), "days": days, "routines": routines,
            "lanes": lane_rows}


def _cron_fires(cron: str, tz: str, start: datetime, end: datetime) -> list[str]:
    """The fires of `cron` in `tz` over [start, end) as ISO strings, capped at MAX_FIRES, by the
    scheduler's own fire math. A broken cron or zone yields none: it is already reported as a
    problem of its routine or lane.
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


class ScheduleOnceCreate(BaseModel):
    fire_at: str
    reason: str = ""


@router.post("/routines/{slug}/schedule-once", status_code=201)
def arm_schedule_once(request: Request, slug: str, body: ScheduleOnceCreate) -> dict:
    """Arm one future run of the routine."""
    home = server_of(request).routines_home
    routine_info(request, slug)
    try:
        fire_at = schedule_once.parse_fire_at(body.fire_at)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    rec = schedule_once.arm(home, slug, fire_at=fire_at,
                            reason=body.reason, requested_by="ui")
    scheduleproj.record_armed(home, rec, slug)
    return {"ok": True, "one_shot": rec}


@router.get("/routines/{slug}/schedule-once")
def list_schedule_once(request: Request, slug: str) -> dict:
    """The armed one-shots and the ledger of those the daemon fired."""
    routine_info(request, slug)
    return schedule_once.describe(server_of(request).routines_home, slug)


@router.delete("/routines/{slug}/schedule-once/{req_id}")
def cancel_schedule_once(request: Request, slug: str, req_id: str) -> dict:
    """Cancel one armed one-shot; 404 when it is not armed."""
    home = server_of(request).routines_home
    if schedule_once.cancel(home, slug, req_id) == 0:
        raise HTTPException(404, f"no armed one-shot {req_id!r} on {slug!r}")
    scheduleproj.record_event(home, hook_id=req_id, event="cancelled",
                              detail=f"cancelled from the routine page ({slug})")
    return {"ok": True, "cancelled": 1}
