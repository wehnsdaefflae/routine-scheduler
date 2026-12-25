"""Ask for a graceful daemon restart, to pick up committed code, or withdraw the request
(`daemon/restart.py` says when a pending one fires). It is the same sentinel anything else that
wants a restart drops, so the console shows and withdraws those requests too.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json
from rsched.daemon import restart as restart_ctl

router = APIRouter()


@router.post("/settings/restart")
def request_restart(request: Request) -> dict:
    """Request the restart, and say what stands before the exit: `active_runs` to wait for, and
    how many of them are `parked` on a person, which defer it without a deadline.
    """
    atomic_write_json(restart_ctl.sentinel_path(request.app.state.server),
                      {"ts": now_iso(), "via": "web-settings"})
    states = request.app.state.runner.active_states()
    return {"ok": True, "active_runs": len(states),
            "parked": sum(s in restart_ctl.PARKED for s in states)}


@router.delete("/settings/restart")
def withdraw_restart(request: Request) -> dict:
    """Withdraw a request that has not fired yet; harmless when there is none."""
    restart_ctl.clear_request(request.app.state.server)
    return {"ok": True}
