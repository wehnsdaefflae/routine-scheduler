"""The hook stream's readings, served to the console: what fires next, who spoke into which
run, and what the whole stream holds and whose it is (`readmodels/hook_activity`).

One route for all of them, because they are one panel and one fold of one file: asking for them
separately would parse `.control/hooks.jsonl` twice or three times per refresh to answer parts
of the same question. Operator-only like the other fleet reads — the deliveries list carries the
first line of everything the operator typed into every run on the instance, which is exactly the
cross-routine reading `app.ROUTINE_TOKEN_DENIED_READS` exists to keep out of a run's reach.

Not on any bus-event path: the panel refreshes on its own timer and on `run_finished`, so this
answer is never recomputed per bus tick.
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
    """`next_fires`: the one-shots still armed and firing within `horizon_h`, soonest first,
    each with its target routine, instant, reason and who armed it — and `overdue` true for one
    whose instant has passed and the daemon has not consumed yet (never dropped: that is a
    one-shot about to fire late, which is a thing to see).

    `deliveries`: injection and run-tree hooks from the last `since_h` hours, newest first —
    the run, its turn, WHO spoke (`who` renders the channel in words, `person` says whether it
    was a human at a console) and the freight's first line. A run-tree row whose write failed
    carries `undelivered` with the sentence that says so: the stream is the only record of that
    failure anywhere, because a run-tree hook gets no `R<n>`.

    `whole_stream`: every row of the stream folded by WHOM it concerns
    (`readmodels/hook_recipients`) — per recipient the row count, the per-source
    breakdown and the newest stamp, ordered by
    weight, with `queue` true for the two groups that name work for a person (triage and the
    operator). It carries `covered` beside `total` so a reader can see that the fold really did
    account for the whole file: unlike the two lists above it is NOT windowed, because "what is
    in the stream" is not a question about the last day.

    Both windows are echoed back, so the panel renders the window it was actually served.

    Each whole-stream row carries its BAND and `bands` the per-band totals: the queues a person
    drains, the routines the fleet still holds, and the recipients that are GONE. `registry.scan`
    is what makes the last one knowable — the same authority `api_items._fleet` reads for
    `unroutable`, and it is the daemon's own (`.archive/` skipped: an archived incarnation starts
    no run and owns no inbox).
    """
    server = request.app.state.server
    return activity(server, horizon_h=horizon_h, since_h=since_h,
                    installed=set(registry.scan(server)))
