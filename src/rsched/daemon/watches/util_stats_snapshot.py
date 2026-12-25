"""The one writer of the util-stats snapshot: recomputed once per burst of run events.

A pass walks the library's git log and every new transcript, so it runs in a thread and a burst
of finishes costs one. Only `run_*` events wake it — every model call is a bus event too. A run
started outside the daemon publishes none, so the next daemon-fired run brings its figures in.
"""

from __future__ import annotations

import asyncio
import logging

from rsched.config import ServerConfig
from rsched.daemon.events import EventBus
from rsched.readmodels.stats import util_calls

log = logging.getLogger("rsched.util_stats_watch")

#: Silence that ends a burst, and the longest a pass may be deferred while events keep coming: a
#: busy fleet never goes quiet. Generous, because nobody waits on this file.
_QUIET_S = 5.0
_MAX_COALESCE_S = 60.0


def _is_run_event(event: object) -> bool:
    return (isinstance(event, dict)
            and str(event.get("event") or "").startswith("run_"))


async def _write(server: ServerConfig) -> None:
    """One snapshot pass, in a thread. Never raises: a dead listener would freeze the snapshot for
    the rest of the process's life.
    """
    try:
        await asyncio.to_thread(util_calls.write_util_stats_snapshot, server)
    except Exception as exc:
        log.warning("util-stats snapshot pass failed: %s", exc, exc_info=True)


async def bus_listener(server: ServerConfig, bus: EventBus) -> None:
    """Rewrite the snapshot once per burst of run events, for the daemon's lifetime. Sequential, so
    two passes never overlap.
    """
    loop = asyncio.get_running_loop()
    with bus.subscribe() as q:
        while True:
            if not _is_run_event(await q.get()):
                continue
            deadline = loop.time() + _MAX_COALESCE_S
            while (left := deadline - loop.time()) > 0:
                try:
                    await asyncio.wait_for(q.get(), timeout=min(_QUIET_S, left))
                except TimeoutError:
                    break
            await _write(server)
