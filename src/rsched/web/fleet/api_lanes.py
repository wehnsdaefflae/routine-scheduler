"""Lane CRUD, the instance's mid-chain-failure default, and "Run now", over the store in
`fleet/lanes.py`.

A lane decides WHEN routines fire and owns nothing else, so no body here carries config: what a
routine may do and reach is in its own routine.yaml, and deleting a lane changes only timing
(docs/lanes-tags.md). This layer records; the daemon fires, and every write that moves its fire
table is followed by a rescan.
"""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from rsched.config import schedule, timezone
from rsched.fleet import lane_runs, lanes
from rsched.runs import registry

router = APIRouter(tags=["lanes"])

#: Every body here refuses unknown keys: a silently dropped stray reads as "saved".
_STRICT = ConfigDict(extra="forbid")


class MemberSpec(BaseModel):
    """One membership record: the routine's slug."""

    model_config = _STRICT
    slug: str = Field(min_length=1)


class LaneCreate(BaseModel):
    """A new lane. `schedule` is `{"friendly": {…}}`, the spec the routine schedule editor
    sends; the cron is built here and the server's time zone recorded beside it.
    """

    model_config = _STRICT
    name: str = Field(min_length=1)
    members: list[MemberSpec] = Field(default_factory=list)
    on_failure: str | None = None
    schedule: dict | None = None


class LanePatch(BaseModel):
    """An edit; a None field is left unchanged. `on_failure: null` means "inherit the instance
    default", so `set_on_failure` says whether that field is part of the edit at all. `paused`
    stops the lane's cron from arming its chain, and "Run now" still works.
    """

    model_config = _STRICT
    name: str | None = None
    members: list[MemberSpec] | None = None
    on_failure: str | None = None
    set_on_failure: bool = False
    schedule: dict | None = None
    paused: bool | None = None


class DefaultBody(BaseModel):
    """What a chain does when a member fails, for every lane that sets no policy of its own."""

    model_config = _STRICT
    default_on_failure: str


def _routines_home(request: Request) -> Path:
    return request.app.state.server.routines_home


def _rescan(request: Request) -> None:
    """Move the daemon's fire table and member-suppression set now, not at its next periodic
    rescan: until then a deleted lane stays armed and its members' own crons suppressed.
    """
    request.app.state.scheduler.rescan()


def _validate_members(request: Request, members: list[MemberSpec],
                      *, already: Collection[str] = ()) -> list[dict]:
    """The store's member records, once every slug the caller ADDS names a real routine — a
    disabled one is allowed. The store validates shape only; existence is checked here.

    `already`, the slugs the lane holds today, is exempt: routines are deleted out of band, and
    an editor sends the members it keeps along with the one it changes, so a stale member would
    otherwise lock the lane against every edit. `rsched validate` names the stale ones.
    """
    if not members:
        return []
    known = set(registry.scan(request.app.state.server)) | set(already)
    unknown = [m.slug for m in members if m.slug not in known]
    if unknown:
        raise HTTPException(400, f"unknown routine(s): {', '.join(sorted(unknown))}")
    return [{"slug": m.slug} for m in members]


def _schedule_to_cron(spec: dict | None) -> tuple[str, str] | None:
    """The body's `schedule` as (cron, tz), or None when it was omitted. A friendly `manual`
    spec yields ("", ""): the lane is unscheduled and its members' own crons fire again. A bad
    spec is a 400.
    """
    if spec is None:
        return None
    try:
        cron = schedule.friendly_to_cron(spec.get("friendly") or {})
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, f"bad schedule: {exc}") from exc
    return (cron, timezone.server_tz() if cron else "")


@router.get("/lanes")
def list_lanes_route(request: Request) -> dict:
    """The Routines page's lane payload: the instance default, every lane with its schedule as
    a friendly spec and as a sentence (so no client parses a cron), the chains `in_flight` by
    lane id, and `known_routines`, what the member picker offers.
    """
    home = _routines_home(request)
    catalog = registry.scan(request.app.state.server)
    return {"default_on_failure": lanes.default_on_failure(home),
            "on_failure_vocab": list(lanes.ON_FAILURE),
            "lanes": [{**lane, "schedule_friendly": schedule.cron_to_friendly(lane["cron"]),
                       "schedule_desc": schedule.describe(lane["cron"]) if lane["cron"] else ""}
                      for lane in lanes.list_lanes(home)],
            "in_flight": {str(run["lane_id"]): {"cursor": run.get("cursor", 0),
                                                "status": run.get("status"),
                                                "members": run.get("members", []),
                                                "log": run.get("log", [])}
                          for run in lane_runs.in_flight(home)},
            "known_routines": [{"slug": slug, "name": info.cfg.name or slug}
                               for slug, info in sorted(catalog.items())],
            "server_tz": timezone.server_tz()}


@router.put("/lanes/default")
def set_default(request: Request, body: DefaultBody) -> dict:
    """Set the instance's mid-chain-failure default; a value outside the vocabulary is a 400."""
    try:
        value = lanes.set_default_on_failure(_routines_home(request), body.default_on_failure)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "default_on_failure": value}


@router.post("/lanes")
def create_lane(request: Request, body: LaneCreate) -> dict:
    """Create a lane. What the store refuses, a routine already in another lane included, is a
    400.
    """
    members = _validate_members(request, body.members)
    sched = _schedule_to_cron(body.schedule)
    cron, tz = sched or ("", "")
    try:
        lane = lanes.create(_routines_home(request), name=body.name, members=members,
                            on_failure=body.on_failure, cron=cron, tz=tz)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if sched is not None:
        _rescan(request)
    return {"ok": True, "lane": lane}


@router.patch("/lanes/{lane_id}")
def update_lane(request: Request, lane_id: str, body: LanePatch) -> dict:
    """Edit a lane; 404 when there is none, 400 for what the store refuses."""
    home = _routines_home(request)
    members = None
    if body.members is not None:
        held = lanes.member_slugs(lanes.get(home, lane_id) or {})
        members = _validate_members(request, body.members, already=held)
    sched = _schedule_to_cron(body.schedule)
    cron, tz = sched or (None, None)
    try:
        lane = lanes.update(home, lane_id, name=body.name, members=members,
                            on_failure=body.on_failure if body.set_on_failure else lanes.UNSET,
                            cron=cron, tz=tz, paused=body.paused)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if lane is None:
        raise HTTPException(404, f"no lane {lane_id!r}")
    if sched is not None or members is not None or body.paused is not None:
        _rescan(request)
    return {"ok": True, "lane": lane}


@router.delete("/lanes/{lane_id}")
def delete_lane(request: Request, lane_id: str) -> dict:
    """Delete a lane; its members return to their own crons at once."""
    if not lanes.delete(_routines_home(request), lane_id):
        raise HTTPException(404, f"no lane {lane_id!r}")
    _rescan(request)
    return {"ok": True}


@router.post("/lanes/{lane_id}/run")
def run_lane(request: Request, lane_id: str) -> dict:
    """Arm a sequential fire of the lane, which the daemon picks up on its next tick. The
    failure policy and the member list are fixed NOW, so a later edit never changes this
    chain. 409 while one is already in flight: a lane fires as one chain at a time.
    """
    home = _routines_home(request)
    lane = lanes.get(home, lane_id)
    if lane is None:
        raise HTTPException(404, f"no lane {lane_id!r}")
    if not lane.get("members"):
        raise HTTPException(400, "lane has no members to fire")
    run = lane_runs.arm(home, lane, default_on_failure=lanes.default_on_failure(home),
                        armed_by="ui")
    if run is None:
        raise HTTPException(409, f"lane {lane_id!r} is already running")
    return {"ok": True, "run": run}
