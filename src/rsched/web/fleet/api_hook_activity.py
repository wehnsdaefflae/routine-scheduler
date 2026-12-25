"""The hook stream's readings, served to the console: what fires next, who spoke into which
run, and what the whole stream holds and whose it is (`readmodels/hook_activity`).

One route, because they are one panel and one fold of one file. Operator-only: the deliveries
carry the first line of everything typed into every run on the instance, which
`auth.ROUTINE_TOKEN_DENIED_READS` keeps out of a run's reach.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request

from rsched.readmodels.hook_activity import (
    DEFAULT_HORIZON_H,
    DEFAULT_SINCE_H,
    MAX_HORIZON_H,
    MAX_SINCE_H,
    activity,
)
from rsched.runs import registry

router = APIRouter(tags=["hooks"])


@router.get("/hook-activity")
def hook_activity(
        request: Request,
        horizon_h: Annotated[int, Query(ge=1, le=MAX_HORIZON_H)] = DEFAULT_HORIZON_H,
        since_h: Annotated[int, Query(ge=1, le=MAX_SINCE_H)] = DEFAULT_SINCE_H,
) -> dict:
    """`next_fires`: the one-shots still armed and firing within `horizon_h`, soonest first;
    `overdue` marks one whose instant has passed and the daemon has not consumed yet.

    `deliveries`: injection and run-tree hooks of the last `since_h` hours, newest first — the
    run, its turn, who spoke and the first line. `undelivered` says a run-tree write failed;
    the stream is the only record of that.

    `whole_stream`: EVERY row, never windowed, folded by the recipient it concerns, with
    `covered` beside `total` so a reader can see the fold accounts for the whole file. Its
    bands separate the queues a person drains, the routines the fleet holds, and recipients
    that are gone, which is what `registry.scan` decides here.

    Both windows are echoed back, so the panel names the window it was actually served.
    """
    server = request.app.state.server
    return activity(server, horizon_h=horizon_h, since_h=since_h,
                    installed=set(registry.scan(server)))
