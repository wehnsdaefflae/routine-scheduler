"""Waiting out a provider outage when no other model can take the turn.

A gateway answers for a provider it cannot reach with a 5xx of its own, so the transport's three
tries, a few seconds together, are all that a lost route or a failed name lookup gets. A chain with
another member moves on to it. With none left, ending the run costs its whole context for a fault
that clears by itself, so the same model is asked again for a bounded time first.
"""

from __future__ import annotations

import time

from rsched.endpoints import errorsignal, failover
from rsched.endpoints.base import EndpointError
from rsched.endpoints.transport import retry_base_delay
from rsched.engine.loop.control import POLL_S, RunAborted

from .serving import Serving

#: How long one turn waits for its provider, and the pause between two rounds of tries (both in
#: `retry_base_delay` units). As long as a cooldown: by then a cooled chain member is usable again.
PATIENCE, STEP = failover.COOLDOWN_S, 10.0


def is_outage(exc: EndpointError) -> bool:
    """Whether the provider answered with a server fault that waiting can clear: a retryable 5xx
    that declares no spent quota, unpayable account or rejected credential.
    """
    signal = errorsignal.of(exc)
    return (exc.retryable and (signal.status or 0) >= 500
            and not errorsignal.durable_exhaustion(signal))


def wait_out(loop, serving: Serving, exc: EndpointError) -> bool:
    """Pause, then leave the serving model ready to be asked again; False when this is no outage or
    the turn's patience is spent. An abort ends the pause as `RunAborted`.
    """
    if not is_outage(exc):
        return False
    unit, now = retry_base_delay(), time.monotonic()
    if serving.outage_since is None:
        serving.outage_since = now
        loop.ctx.transcript.event("error", {
            "where": "endpoint",
            "message": (f"{serving.label} is unavailable and no other model can take the turn: "
                        f"{str(exc)[:300]} — asking it again for up to {PATIENCE / 60:g} minutes "
                        f"before the run fails"),
            "outage": {"model": serving.label, "patience_s": PATIENCE}})
    if now - serving.outage_since >= PATIENCE * unit:
        return False
    _pause(loop, STEP * unit)
    failover.clear(serving.ref.endpoint, serving.ref.model)
    return True


def _pause(loop, seconds: float) -> None:
    until = time.monotonic() + seconds
    while (left := until - time.monotonic()) > 0:
        if loop._aborted():
            raise RunAborted
        time.sleep(min(left, POLL_S))
