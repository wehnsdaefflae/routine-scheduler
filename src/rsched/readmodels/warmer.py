"""Recompute the two expensive read models off the request: the Decisions catalog every open tab
polls, and the fleet-wide fold of what each change did.

Both are memoized on their sources, so the daemon pays the recompute in a thread right after the
events that invalidate them. The request path still computes on a miss: a model never warmed is
slower, never stale. Decisions always come first, because a person is waiting on them, and at
boot the fold waits until the scheduler's boot and the reconnecting tabs are done.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from rsched.config import ServerConfig

log = logging.getLogger("rsched.web")

#: Silence that ends a burst of run events, and the longest a pass waits while they keep coming.
_QUIET_S = 2.0
_MAX_COALESCE_S = 15.0

#: The longest the boot pass waits for the scheduler's boot; past it, it warms anyway.
BOOT_WAIT_MAX_S = 120.0

#: How long after the boot pass the fleet-wide fold is first computed — past the reconnect burst.
BOOT_SETTLE_S = 60.0

#: The events that move them: a run's (its status, its usage row, its questions) and a
#: question's own (`question_asked`/`question_answered`). Never `llm_*`, which every model call
#: of every live run publishes several times a second.
_PREFIXES = ("run_", "question_")


def _moves_a_read_model(event: object) -> bool:
    return isinstance(event, dict) and str(event.get("event") or "").startswith(_PREFIXES)


def warm(server: ServerConfig, *, decisions: bool = True, effects: bool = True) -> None:
    """One pass, Decisions first: recompute what moved, in the caller's thread. A model that
    raises is skipped — the request path will compute it itself, and report what it raises there.
    """
    from rsched.measures.changes import effects as effects_read

    from .decisions import catalog

    steps: list[tuple[str, Callable[[], object]]] = []
    if decisions:
        steps.append(("decisions", lambda: catalog.open_decisions(server)))
    if effects:
        steps.append(("change effects", lambda: effects_read.changes(server.routines_home)))
    for name, compute in steps:
        try:
            compute()
        except Exception as exc:
            log.warning("read-model warm: %s raised: %s", name, exc, exc_info=True)


async def bus_listener(server: ServerConfig, bus: Any,
                       ready: asyncio.Event | None = None) -> None:
    """The boot pass once `ready` (the scheduler's `booted`) is set, then one pass per burst of
    run or question events, for the daemon's lifetime.
    """
    loop = asyncio.get_running_loop()
    with bus.subscribe() as q:
        if ready is not None:
            try:
                await asyncio.wait_for(ready.wait(), timeout=BOOT_WAIT_MAX_S)
            except TimeoutError:
                log.warning("read-model warm: the scheduler's boot did not finish in %.0f s; "
                            "warming anyway", BOOT_WAIT_MAX_S)
        await asyncio.to_thread(warm, server, effects=False)
        fold_at: float | None = loop.time() + BOOT_SETTLE_S     # the boot pass's second half
        while True:
            # due by the clock, never by an empty queue: a busy fleet never lets the queue empty
            if fold_at is not None and loop.time() >= fold_at:
                await asyncio.to_thread(warm, server, decisions=False)
                fold_at = None
            wait = None if fold_at is None else fold_at - loop.time()
            try:
                event = await asyncio.wait_for(q.get(), timeout=wait)
            except TimeoutError:
                continue
            if not _moves_a_read_model(event):
                continue
            deadline = loop.time() + _MAX_COALESCE_S
            while (left := deadline - loop.time()) > 0:
                try:
                    await asyncio.wait_for(q.get(), timeout=min(_QUIET_S, left))
                except TimeoutError:
                    break
            await asyncio.to_thread(warm, server, effects=fold_at is None)
