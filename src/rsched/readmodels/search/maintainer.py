"""The daemon's index-warming loop: it keeps the backlog drained, so that the top-up a query
makes stays cheap.
"""

from __future__ import annotations

import asyncio
import logging

from .index import SearchIndex

log = logging.getLogger("rsched.readmodels.search")

#: The pause between passes once nothing is pending, and while a backlog remains.
IDLE_INTERVAL_S = 60.0
BACKLOG_INTERVAL_S = 1.0
#: How long one pass may hold the index's writer.
PASS_BUDGET_S = 15.0


async def maintain(index: SearchIndex) -> None:
    """Run bounded refresh passes in a worker thread for the daemon's lifetime. A pass that
    raises is logged and retried: search freshness must never take the daemon down.
    """
    while True:
        pending = 0
        try:
            pending = (await asyncio.to_thread(index.refresh, PASS_BUDGET_S))["pending"]
        except Exception as exc:
            log.warning("search index maintainer: %s", exc)
        await asyncio.sleep(BACKLOG_INTERVAL_S if pending else IDLE_INTERVAL_S)
