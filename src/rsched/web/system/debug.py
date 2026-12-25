"""The daemon's view of itself, for an operator asking why it is slow: what every thread is doing
now, and the last requests that were slow. Read-only, and refused to the routine token
(`auth.ROUTINE_TOKEN_DENIED_READS`): a run has no use for the daemon's stacks.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from .threadreport import thread_report

router = APIRouter(tags=["debug"])


@router.get("/debug/threads")
async def debug_threads(request: Request) -> dict:
    return thread_report(request.app.state)


@router.get("/debug/slow")
async def debug_slow(request: Request) -> dict:
    """The recent requests over the threshold, as `diagnostics/slow_requests.py` recorded them."""
    state = request.app.state
    return {"slow_request_s": state.slow_request_s, "requests": list(state.slow_requests)}
