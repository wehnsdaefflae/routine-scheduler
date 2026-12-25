"""The dashboard CARD of a routine, and the list of them all.

A card needs three facts that each live in one store for the whole fleet: monthly spend, the lane
that fires each member, and what the last runs left for the operator. The caller reads each once
and hands it to every card; read per card, each would be a scan of its store.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Request

from rsched.config import schedule
from rsched.endpoints.usage import TOKEN_KEYS
from rsched.fleet import lanes
from rsched.readmodels.attention import attention_for_runs
from rsched.readmodels.decisions.catalog import snooze_active
from rsched.readmodels.stats.spend import monthly_spend
from rsched.readmodels.stats.token_pace import pace
from rsched.runs import registry

from .lookup import catalog, server_of

router = APIRouter(tags=["routines"])

#: Above this many unanswered deferred asks, a card flags a decision backlog.
DEFERRED_BACKLOG_N = 5

#: How many recent runs the dashboard's heartbeat strip shows.
HEARTBEAT_RUNS_N = 15


def lane_ref(lane: dict | None) -> dict | None:
    """A lane as a routine's pages name it: enough to link to, None for no lane."""
    return {"id": lane["id"], "name": lane["name"]} if lane else None


def _spend_line(monthly: dict, slug: str) -> dict | None:
    """This month and last from the spend series; None for a routine that has spent nothing."""
    months = monthly.get("months") or []
    cells = (monthly.get("by_routine") or {}).get(slug) or {}
    if not months or not cells:
        return None
    current = months[-1]
    prev = months[-2] if len(months) > 1 else None
    return {"month": current, "current": cells.get(current),
            "prev_month": prev, "prev": cells.get(prev) if prev else None}


def _awaiting_questions(info: registry.RoutineInfo) -> list[dict]:
    """Questions waiting on the user: unanswered and not snoozed. The same visibility the
    Decisions page and badge apply, so a card's count cannot disagree with them.
    """
    now = datetime.now(UTC)
    return [q for q in info.open_questions
            if not q.get("answered") and not snooze_active(q.get("snoozed_until"), now)]


def _schedule_fields(info: registry.RoutineInfo, lane: dict | None, *,
                     own_fires: dict[str, datetime], lane_fires: dict[str, datetime]) -> dict:
    """The card's `schedule_desc` + `next_fire`: when the scheduler actually STARTS this routine.

    A member of a scheduled lane is fired by the lane, so its own cron names no time it runs at.
    Its `next_fire` is the moment the lane's chain starts, which a later member follows. A paused
    lane has none; neither has a member that is switched off or retired, which the chain skips.
    """
    if lane is None:
        own = own_fires.get(info.slug)
        return {"schedule_desc": schedule.describe(info.cfg.cron),
                "next_fire": own.isoformat() if own else None}
    when = "lane paused" if lane.get("paused") else schedule.describe(lane["cron"])
    nxt = lane_fires.get(lane["id"]) if info.fireable else None
    return {"schedule_desc": f"Lane “{lane['name']}” — {when}",
            "next_fire": nxt.isoformat() if nxt else None}


def routine_card(request: Request, info: registry.RoutineInfo, *, monthly: dict,
                 lane_of: dict[str, dict], attention: dict[str, list[dict]] | None = None) -> dict:
    """One routine's card. `monthly`, `lane_of` (`lanes.scheduled_lane_by_member`) and
    `attention` (`attention_for_runs`, keyed by run dir) are the caller's, read once for all.
    """
    sched = request.app.state.scheduler
    last = info.last_run
    awaiting = _awaiting_questions(info)
    return {
        "slug": info.slug,
        "name": info.cfg.name,
        "description": info.cfg.description,
        "enabled": info.cfg.enabled,
        # reached its finish line — which must read differently from switched off
        "retired": info.retired,
        "tags": info.cfg.tags,
        "cron": info.cfg.cron,
        "tz": info.cfg.tz,
        **_schedule_fields(info, lane_of.get(info.slug), own_fires=sched.next_fires,
                           lane_fires=sched.lane_next_fires),
        "active_run": info.active_run.run_id if info.active_run else None,
        "active_state": info.active_run.state if info.active_run else None,
        # `attention` keeps the server's order; no surface re-sorts it
        "last_run": ({"run_id": last.run_id, "ts": last.ts, "state": last.state,
                      "summary": last.summary[:280], "turns": last.turn,
                      "usage": last.usage, "elapsed_s": last.elapsed_s,
                      "attention": (attention or {}).get(str(last.dir), []),
                      "deliverables": last.deliverables} if last else None),
        # the heartbeat strip, newest first
        "recent_runs": [{"run_id": r.run_id, "ts": r.ts, "state": r.state,
                         "outcome": r.outcome, "turns": r.turn, "elapsed_s": r.elapsed_s,
                         "volume": sum(int(r.usage.get(k) or 0) for k in TOKEN_KEYS),
                         "notional": r.usage.get("notional"), "cost": r.usage.get("cost") or 0}
                        for r in info.runs[:HEARTBEAT_RUNS_N]],
        "open_questions": len(awaiting),
        "decision_backlog": sum(1 for q in awaiting
                                if q.get("mode", "deferred") != "blocking")
                            > DEFERRED_BACKLOG_N,
        "problems": info.problems,
        "improve": info.cfg.improve, "chain_actions": info.cfg.chain_actions,
        "spend": _spend_line(monthly, info.slug),
        # where this month's token rate lands by month end, which spend alone does not say
        "token_pace": pace(monthly, info.slug),
    }


@router.get("/routines")
def list_routines(request: Request) -> list[dict]:
    server = server_of(request)
    infos = list(catalog(request).values())
    monthly = monthly_spend(server)
    lane_of = lanes.scheduled_lane_by_member(server.routines_home)
    attention = attention_for_runs(server.routines_home,
                                   [i.last_run.dir for i in infos if i.last_run])
    return [routine_card(request, info, monthly=monthly, lane_of=lane_of, attention=attention)
            for info in infos]
