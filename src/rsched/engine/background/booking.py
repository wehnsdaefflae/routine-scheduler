"""What a backgrounded call SPENT, booked whatever the run then felt about the answer.

A background thread's model spend is PARKED under the thread's name (`RunContext.add_usage`)
and booked at a turn boundary, never mid-turn. A CANCELLED call can park its reading only once
the provider answers, after the call has left the live list; `LateSpend` remembers it is owed,
so the tokens land at the first boundary after they arrive. Nothing is booked at cancel time
for a call still running: that would charge an estimate.
"""

from __future__ import annotations

from rsched.engine.loop.run_context import BACKGROUND_THREAD_PREFIX, RunContext


def parking_key(handle: str) -> str:
    """The slot one call's thread parks its spend in — which is that thread's NAME, because
    `run_context.background_parking_key` can only tell a background thread by it.
    """
    return f"{BACKGROUND_THREAD_PREFIX}{handle}"


def book(ctx: RunContext, handle: str) -> dict:
    """Pop and book whatever `handle`'s thread has parked. Empty for a call that spent no
    tokens (a `util`, a `read_file`), which is the common case and books nothing.
    """
    spent = ctx.take_deferred_usage(parking_key(handle))
    if spent:
        ctx.add_usage(spent)
    return spent


class LateSpend:
    """The cancelled calls whose reading may still arrive, by handle. A reading books at most
    once: a paid handle leaves the ledger.
    """

    def __init__(self) -> None:
        self._owed: dict[str, str] = {}      # handle -> kind

    def owe(self, handle: str, kind: str) -> None:
        """Remember a cancelled call that had not landed, so had parked nothing yet."""
        self._owed[handle] = kind

    def sweep(self, ctx: RunContext) -> None:
        """Book every reading that has arrived since the last boundary, each with its own
        `observation` event. A handle with nothing parked stays owed.
        """
        for handle, kind in list(self._owed.items()):
            spent = book(ctx, handle)
            if not spent:
                continue
            del self._owed[handle]
            ctx.transcript.event("observation", {
                "kind": kind, "background": True, "handle": handle,
                "cancelled": True, "late_booking": True, "usage_booked": spent,
                "note": "this call was cancelled before the provider answered; the answer "
                        "arrived afterwards and was never delivered, and this is its spend — "
                        "booked at the first boundary after it landed, because the tokens were "
                        "spent at the provider whichever way the run then felt about the "
                        "answer"},
                turn=ctx.turn)
