"""Ingesting the console's own traces: the browser batches light events (`static/data/trace.js`) and
posts them here. What a row holds is `trace_store`'s.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from . import trace_store

router = APIRouter(tags=["traces"])

#: The kinds the browser may write; any other is dropped, so the store never grows a kind nobody
#: reads. Held equal to what `static/` emits (tests/web/diagnostics/test_trace_kinds_agree.py): a
#: kind missing here loses its rows with a 200. `run-question` records when a blocking question
#: reached the surface the operator reads, which the question's own record cannot tell.
KINDS = ("nav", "click", "submit", "error", "reconnect", "freeze", "slow", "load",
         "run-question", "render")
MAX_BATCH = 100


class TraceEvent(BaseModel):
    """One event as the browser sends it. `ts` is when it happened by the browser's clock, or
    empty.
    """

    kind: str
    view: str = ""
    target: str = ""
    detail: str = ""
    ts: str = ""


class TraceBatch(BaseModel):
    events: list[TraceEvent] = Field(max_length=MAX_BATCH)


@router.post("/ui-trace")
def ingest(request: Request, body: TraceBatch) -> dict:
    """Store the batch's known kinds; `recorded` is how many rows were written."""
    return {"recorded": trace_store.append(request.app.state.server,
                                           [ev.model_dump() for ev in body.events
                                            if ev.kind in KINDS])}
