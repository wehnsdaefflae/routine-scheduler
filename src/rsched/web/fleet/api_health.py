"""The health stream's readings, served to the console: work the fleet owed and did not do, the
raw records, the recurring wrong turns, and the cost regressions.

Apart from `/api/stats`, which answers what the fleet SPENT: a refused fire, a stopped chain or a
capped trigger produces no run, so nothing built over runs can show it.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request

from rsched.health.reads import DEFAULT_LIMIT, MAX_LIMIT, blocked_fleet, recent_events
from rsched.health.stream import DEFAULT_WINDOW_DAYS, MAX_WINDOW_DAYS
from rsched.readmodels.costs import regressions
from rsched.readmodels.health.conditions import checker
from rsched.readmodels.health.operator_blocks import annotate
from rsched.readmodels.health.wrong_turns import fold as fold_wrong_turns

router = APIRouter(tags=["health"])


@router.get("/health/blocked")
def blocked(request: Request,
            days: Annotated[int, Query(ge=1, le=MAX_WINDOW_DAYS)] = DEFAULT_WINDOW_DAYS,
            ) -> dict:
    """Work the fleet owed and did not do in the last `days`: `rows` is one entry per
    (event, subject), newest first, and `vocabulary` says what each event name means, so the
    console renders a label it was not compiled with. An empty list is the good reading.

    A row's `kind` names its unit: an INCIDENT carries `count`, a STANDING condition carries
    `standing_hours` and NO count, because its writer files a row a day while one fact holds.
    Hence `incident_total` and `standing_rows`, and no single total over two units.

    `operator` marks a row nothing inside the system will clear, with `waiting_on_you` saying
    what a person can do, and `operator_total` counts those ROWS, not their occurrences: it is
    the header badge's number. A row whose condition is known to be over is `resolved`: it
    stays on the panel and leaves the badge.
    """
    return annotate(blocked_fleet(request.app.state.server, days=days),
                    still_holds=checker(request.app.state))


@router.get("/health/events")
def events(request: Request,
           limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
           routine: str = "",
           event: str = "",
           ) -> dict:
    """The stream's own RECORDS, newest first — `events`, with `total` (how many matched) and
    `limit` (how many this answer carries). `routine` and `event` narrow by exact name; nothing
    is folded or windowed, so every event the writers produce is visible.

    It is a route because `.control/` is not listable from inside a routine's run: a run
    fetches the stream here like any other read surface.
    """
    return recent_events(request.app.state.server, limit=limit, routine=routine, event=event)


@router.get("/health/wrong-turns")
def wrong_turns(request: Request,
                days: Annotated[int, Query(ge=1, le=MAX_WINDOW_DAYS)] = DEFAULT_WINDOW_DAYS,
                ) -> dict:
    """The window's wrong turns folded by CAUSE: one row per masked error detail with its
    count, routines and models, most frequent first. Not blocked work — a wrong turn is
    re-driven and its run goes on — but the mistakes that recur, which is what an engine,
    schema or prompt fix is aimed at.
    """
    return fold_wrong_turns(request.app.state.server, days=days)


@router.get("/health/cost-regressions")
def cost_regressions(
        request: Request,
        days: Annotated[int, Query(ge=1, le=regressions.MAX_WINDOW_DAYS)] = (
            regressions.DEFAULT_WINDOW_DAYS),
) -> dict:
    """The latest `cost_trend_degraded` finding per subject in the last `days`, for the Stats
    page's panel: `rows` newest first, each with its attribution and the `slug` whose
    development view holds the per-run cost profile. Not blocked work: a regression is how the
    fleet is changing.
    """
    return regressions.regressions(request.app.state.server, days=days)
