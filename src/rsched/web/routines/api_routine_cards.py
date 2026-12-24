"""The dashboard CARD for one routine, and the list endpoint that builds them all.

Split out of `api_routines` when D304 put the attention classes on the card and the file
crossed the house size bar. The seam is the one it already had twice over: this module answers
"what does the grid of routines look like", while `api_routines` answers "what is this ONE
routine" — the detail payload, the setup surface, recipe health and its revert, the phase graph.

The THREE READS THIS MODULE MAKES ONCE for every card it builds — the monthly spend series, the
scheduled lane by member, and the attention rows of every card's last run — are the reason the
list endpoint and `_card` belong together: each of them would otherwise be a per-card scan of a
whole store, and the attention fold is the one that made that cost visible (it opened the health
stream once per card before `attention_for_runs` existed).
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Request

from rsched.config import schedule
from rsched.endpoints.catalog.prices import USAGE_KEYS
from rsched.fleet import lanes
from rsched.readmodels.attention import attention_for_runs
from rsched.readmodels.decisions.decisions_read import _snooze_active
from rsched.readmodels.stats.stats import monthly_spend
from rsched.readmodels.token_pace import pace
from rsched.runs import registry

from .routines_common import _catalog, _state

router = APIRouter(tags=["routines"])

# Above this many unanswered deferred asks, a routine's card flags a decision backlog —
# the operator question is "which routine is silently starving on my input".
DEFERRED_BACKLOG_N = 5

# The dashboard heartbeat strip shows this many recent runs per routine — enough to see a
# flaky week at a glance without growing the card payload (the registry already parses
# every run's status.json, so this is a slice of data in hand, not a new scan).
HEARTBEAT_RUNS_N = 15


def _spend_line(monthly: dict, slug: str) -> dict | None:
    """This month + last month from the durable spend series — the card's compact answer
    to "what does this cost me and is it growing".
    """
    months = monthly.get("months") or []
    cells = (monthly.get("by_routine") or {}).get(slug) or {}
    if not months or not cells:
        return None
    current = months[-1]
    prev = months[-2] if len(months) > 1 else None
    return {"month": current, "current": cells.get(current),
            "prev_month": prev, "prev": cells.get(prev) if prev else None}


def _awaiting_questions(info: registry.RoutineInfo) -> list[dict]:
    """Questions genuinely waiting on the user: unanswered AND not snoozed into the
    future. This is the exact visibility the Decisions badge and page apply (they hide
    snoozed items by design — a snoozed decision is deliberately quiet), so a card's
    open-question count can never disagree with the badge.
    """
    now = datetime.now(UTC)
    return [q for q in info.open_questions
            if not q.get("answered") and not _snooze_active(q.get("snoozed_until"), now)]


def _schedule_fields(info: registry.RoutineInfo, lane: dict | None, *,
                     own_fires: dict[str, datetime], lane_fires: dict[str, datetime]) -> dict:
    """The card's `schedule_desc` + `next_fire`: when the scheduler actually STARTS this routine.

    A member of a scheduled lane is fired by the lane (D71), so its own cron, empty or
    suppressed, names no time it runs at. Read from that cron, every lane member's page said
    "Manual" beside a lane tile saying the lane fires it;
    a member that kept an old cron showed a daily time the scheduler never uses. `next_fire` is
    the lane's: the moment its chain starts, which a later member follows. A paused lane has
    none; neither has a member that is switched off or retired, which the chain skips.
    """
    if lane is None:
        own = own_fires.get(info.slug)
        return {"schedule_desc": schedule.describe(info.cfg.cron),
                "next_fire": own.isoformat() if own else None}
    when = "lane paused" if lane.get("paused") else schedule.describe(lane["cron"])
    nxt = lane_fires.get(lane["id"]) if info.fireable else None
    return {"schedule_desc": f"Lane “{lane['name']}” — {when}",
            "next_fire": nxt.isoformat() if nxt else None}


def _card(request: Request, info: registry.RoutineInfo, *, monthly: dict,
          lane_of: dict[str, dict], attention: dict[str, list[dict]] | None = None) -> dict:
    """One routine's dashboard card. `monthly` (the spend series), `lane_of`
    (`lanes.scheduled_lane_by_member`) and `attention`
    (`readmodels/attention.attention_for_runs`, keyed by run dir) are read ONCE by the caller
    for every card it builds.
    """
    sched = _state(request).scheduler
    last = info.last_run
    return {
        "slug": info.slug,
        "name": info.cfg.name,
        "description": info.cfg.description,
        "enabled": info.cfg.enabled,
        # FINISHED, not switched off. It reached its finish line, so the scheduler stops
        # firing this routine (registry.RoutineInfo.retired) — derived from its own finish
        # line, nothing written. The two must read differently everywhere: one
        # routine is DONE, the other was turned off, and a single "disabled" chip said neither.
        "retired": info.retired,
        "tags": info.cfg.tags,
        "cron": info.cfg.cron,
        "tz": info.cfg.tz,
        **_schedule_fields(info, lane_of.get(info.slug), own_fires=sched.next_fires,
                           lane_fires=sched.lane_next_fires),
        "active_run": info.active_run.run_id if info.active_run else None,
        "active_state": info.active_run.state if info.active_run else None,
        # `attention`: the classes of thing that might need him, in the SERVER's order —
        # never re-sorted by a surface (D289). Empty for a run with nothing for him, and the
        # card then reads exactly as it did before the block existed.
        "last_run": ({"run_id": last.run_id, "ts": last.ts, "state": last.state,
                      "summary": last.summary[:280], "turns": last.turn,
                      "usage": last.usage, "elapsed_s": last.elapsed_s,
                      "attention": (attention or {}).get(str(last.dir), []),
                      "deliverables": last.deliverables} if last else None),
        # the heartbeat strip, newest first: state + finish outcome (partial) + flat hover stats
        "recent_runs": [{"run_id": r.run_id, "ts": r.ts, "state": r.state,
                         "outcome": r.outcome, "turns": r.turn, "elapsed_s": r.elapsed_s,
                         "volume": sum(int(r.usage.get(k) or 0) for k in USAGE_KEYS),
                         "notional": r.usage.get("notional"), "cost": r.usage.get("cost") or 0}
                        for r in info.runs[:HEARTBEAT_RUNS_N]],
        "open_questions": len(_awaiting_questions(info)),
        # >N unanswered deferred asks = the routine is starving on decisions; the
        # dashboard flags it loud instead of letting the count quietly grow. Snoozed
        # asks are excluded (the user parked them — not silently starving), so the card
        # count matches the Decisions badge.
        "decision_backlog": sum(1 for q in _awaiting_questions(info)
                                if q.get("mode", "deferred") != "blocking")
                            > DEFERRED_BACKLOG_N,
        "problems": info.problems,
        "improve": info.cfg.improve, "chain_actions": info.cfg.chain_actions,
        "spend": _spend_line(monthly, info.slug),
        # The token COUNT and where this month's rate lands by month end — the spend line
        # above says what was spent, which never answers "when do I run out" (readmodels/
        # token_pace.py; no ceiling is claimed, because per-routine token budgets are unset).
        "token_pace": pace(monthly, info.slug),
    }


@router.get("/routines")
def list_routines(request: Request) -> list[dict]:
    monthly = monthly_spend(_state(request).server)   # one read serves every card
    lane_of = lanes.scheduled_lane_by_member(_state(request).server.routines_home)
    # The attention rows of every card's last run, folded in ONE pass over the health stream
    # (D289/D304). Per-card classification would open the stream once per card on every
    # refresh, which is the gap `attention_for_runs` exists to close — so it belongs here,
    # beside the other two reads this caller makes once for all of them.
    cards = list(_catalog(request).values())
    attention = attention_for_runs(_state(request).server.routines_home,
                                   [i.last_run.dir for i in cards if i.last_run])
    return [_card(request, info, monthly=monthly, lane_of=lane_of, attention=attention)
            for info in cards]


