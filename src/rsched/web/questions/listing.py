"""What the Decisions page shows: the window of decisions, and the snooze that hides one from it.

Whether a decision is answered is derived from the answer waiting in the asker's inbox, never
stored a second time (`readmodels/decisions/catalog`).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from rsched.core.paths import atomic_write_json, read_json
from rsched.messages import questions
from rsched.readmodels.decisions.catalog import record_dir
from rsched.readmodels.decisions.window import SETTLED_MAX, open_window

from .records import announce, standing_record

router = APIRouter()


@router.get("/questions")
def list_questions(request: Request, routine: str = "",
                   settled: Annotated[int, Query(ge=0, le=SETTLED_MAX)] = 0) -> dict:
    """Every open decision, and the `settled` newest of the archive."""
    return open_window(request.app.state, settled=settled, routine=routine)


class Snooze(BaseModel):
    minutes: int = 0   # > 0 hides the record until now+minutes; <= 0 clears the snooze


@router.post("/questions/{qid}/snooze")
def snooze_question(request: Request, qid: str, body: Snooze) -> dict:
    """Hide a decision until a timestamp — noise control, NOT an answer: runs still see the open
    question in their state digest.
    """
    server = request.app.state.server
    match = standing_record(server, qid)
    if match["mode"] == "blocking":
        raise HTTPException(400, "a blocking question parks a live run — answer it, or "
                                 "defer it to the next run instead of snoozing it")
    path = questions.pending_dir(record_dir(server, match)) / f"{qid}.json"
    record = read_json(path)
    if not isinstance(record, dict):
        raise HTTPException(404, f"decision record for {qid!r} is gone")
    until = ""
    if body.minutes > 0:
        until = (datetime.now(UTC) + timedelta(minutes=body.minutes)).isoformat(
            timespec="seconds")
        record["snoozed_until"] = until
    else:
        record.pop("snoozed_until", None)
    atomic_write_json(path, record)
    announce(request, qid, match["routine"])
    return {"ok": True, "snoozed_until": until or None}
