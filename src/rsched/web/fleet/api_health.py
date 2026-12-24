"""The fleet's blocked-work endpoint: the health stream's "this did not happen" events
(`health_stream.BLOCKED_EVENTS`), served to the console.

Separate from `/api/stats` on purpose. Stats answers "what did the fleet spend"; this answers
"what did the fleet owe and not deliver", and those have different sources (the health stream,
not the usage stream), different windows and different readers. A refused fire, a stopped
chain and a capped trigger produce NO run, so nothing on the Runs, Items or Stats surfaces can
carry them — before this endpoint the only reader was a nightly recipe reading the file over
ssh (readmodels/health_stream).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request

from rsched.health.health_reads import DEFAULT_LIMIT, MAX_LIMIT, recent_events
from rsched.health.health_stream import DEFAULT_WINDOW_DAYS, MAX_WINDOW_DAYS, blocked_fleet
from rsched.readmodels.costs import cost_regressions
from rsched.readmodels.health.operator_blocks import annotate
from rsched.readmodels.health.wrong_turns import fold as fold_wrong_turns
from rsched.readmodels.operator_conditions import checker

router = APIRouter(tags=["health"])


@router.get("/health/blocked")
def blocked(request: Request,
            days: Annotated[int, Query(ge=1, le=MAX_WINDOW_DAYS)] = DEFAULT_WINDOW_DAYS,
            ) -> dict:
    """Work the fleet owed and did not do in the last `days`: `rows` is one entry per
    (event, subject) with first/last stamps, the newest detail and its magnitude, newest first;
    `vocabulary` is what each event name means, so the console renders a label it was not
    compiled with.

    A row's magnitude is in the unit its `kind` names (`readmodels/blocked_kinds`, R3418): an
    INCIDENT carries `count` (how many times it happened — that many facts), a STANDING
    condition carries `standing_hours` and NO count, because its writer files one row a day
    while one fact holds and counting those rows would measure daemon uptime. So the payload
    carries `incident_total` and `standing_rows` and no single `total`: one number over two
    units made a nineteen-night backup gap read as nineteen refused fires. Both are 0 on a
    healthy instance — an empty list is the good reading.

    Each row also says WHO can clear it (F796, `readmodels/operator_blocks`): `operator` is
    true for a block nothing inside the system will clear — a stale backup, dropped fires
    under a pause, a one-shot consumed unfired, a lane naming a member that is not a routine
    — and those rows carry `waiting_on_you`, the sentence naming what only he can do.
    `operator_total` counts them as DISTINCT ROWS, which is the number the header badge
    carries: a pause that ate eight fires of one routine is one thing to go and fix, while
    `incident_total` keeps counting occurrences for the panel. The judgement is SERVED for the same
    reason `vocabulary` is — one place decides it, and the console renders what it was not
    compiled with. A row counts only while its condition still HOLDS (`operator_conditions`):
    one known to be over is `resolved`, keeps its place on the panel and leaves the badge.
    """
    return annotate(blocked_fleet(request.app.state.server, days=days),
                    still_holds=checker(request.app.state))


@router.get("/health/events")
def events(request: Request,
           limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
           routine: str = "",
           event: str = "",
           ) -> dict:
    """The health stream's own RECORDS, newest first — `events`, with `total` (how many
    matched) and `limit` (how many of them this answer carries).

    The stream is the instance's record of what fired, what was gated and what was refused, and
    from inside a routine run it is unreadable: `.control/` is not listable for uid 1000 on this
    instance, so `gu rsched logs` raises `PermissionError [Errno 13]` even though the file it
    wants is 0644 (R2764). This web process already parses that file for `/health/blocked`, so
    the route exists to make the stream reachable at all — a run fetches it like any other
    read surface.

    `/health/blocked` stays the right read for "what did the fleet owe and not deliver": it
    folds and it windows. This one neither folds nor windows — `routine` and `event` narrow it
    by exact name, a bounded `limit` takes the newest, and every event the writers produce is
    visible, including the ones no fold keeps.
    """
    return recent_events(request.app.state.server, limit=limit, routine=routine, event=event)


@router.get("/health/wrong-turns")
def wrong_turns(request: Request,
                days: Annotated[int, Query(ge=1, le=MAX_WINDOW_DAYS)] = DEFAULT_WINDOW_DAYS,
                ) -> dict:
    """The window's wrong turns folded by CAUSE (`readmodels/wrong_turns`): one row per masked
    error detail with its count, routines and models, most frequent first. Not blocked work —
    a wrong turn is re-driven and its run goes on — but the list of the mistakes that recur,
    which is what an engine, schema or prompt fix is aimed at.
    """
    return fold_wrong_turns(request.app.state.server, days=days)


@router.get("/health/cost-regressions")
def cost_regressions_read(
        request: Request,
        days: Annotated[int, Query(ge=1, le=cost_regressions.MAX_WINDOW_DAYS)] = (
            cost_regressions.DEFAULT_WINDOW_DAYS),
) -> dict:
    """The latest `cost_trend_degraded` finding per subject in the last `days`
    (`readmodels/cost_regressions`), for the Stats page's Cost regressions panel: `rows` newest
    first, each with its attribution (`scope`, the fleet numbers, the detail) and the `slug`
    whose development view holds the per-run cost profile. Not blocked work — a regression is
    how the fleet is changing, which is why it is not on `/health/blocked`.
    """
    return cost_regressions.regressions(request.app.state.server, days=days)
