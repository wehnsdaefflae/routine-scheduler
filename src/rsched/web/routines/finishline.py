"""The routine page's GOAL: its finish line, which the operator edits here, and what each finished
run delivers, which the recipe's `## Done when` owns and this only shows.

This PUT and the settings page's accept are the only writers of what a person sets; a run can
never write the file. A save that completes the finish line queues the same retirement card a run
or the calendar would, and one that reopens it withdraws that card.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from rsched.config import ServerConfig
from rsched.core.ids import now_iso
from rsched.core.paths import read_json
from rsched.engine.finish import accounting
from rsched.library import donewhen
from rsched.runs import finishline, retirement

from .live_signal import active_run_dir
from .lookup import routine_info, server_of

router = APIRouter(tags=["finish-line"])

#: How many recent runs the Done-when verdict strip shows.
VERDICT_RUNS = 10


class Outcome(BaseModel):
    """One outcome as the operator sets it. The engine's own fields (distance, evidence, which
    run) are refused: a save carries them forward, so no client can invent or erase a verdict.
    """

    model_config = ConfigDict(extra="forbid")
    id: str = ""
    text: str
    judge: str = "you"
    date: str = ""
    status: str = "open"


class FinishLineBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcomes: list[Outcome] = []
    until: str = ""


def verdict_history(routine_dir: Path, limit: int = VERDICT_RUNS) -> list[dict]:
    """`[{run, accounting: {id: [verdict, note]}}]`, newest first, over the runs that carried
    an accounting.
    """
    runs = sorted((routine_dir / "runs").glob("*/status.json"),
                  reverse=True) if (routine_dir / "runs").is_dir() else []
    out = []
    for status in runs:
        doc = read_json(status)
        if isinstance(doc, dict) and doc.get("accounting"):
            out.append({"run": status.parent.name,
                        "accounting": {i: list(v) for i, v in
                                       accounting.parse(doc["accounting"]).items()}})
            if len(out) >= limit:
                break
    return out


def payload(routine_dir: Path) -> dict:
    """The finish line as the page shows it, with the Done-when lines and their verdicts."""
    doc = finishline.load(routine_dir)
    return {**doc, "reached": finishline.reached(doc),
            # The SCHEDULER's local day, because the scheduler judges a date outcome: a viewer in
            # another zone may already be on a different one.
            "today": finishline.today().isoformat(),
            "done_when": donewhen.read(routine_dir),
            "verdicts": verdict_history(routine_dir)}


def checked(body: dict) -> dict:
    """The operator's document as `finishline.normalize` reads it, or the 400 naming what is
    wrong. Apart from `save` so the settings accept can refuse a bad one before it writes anything.
    """
    doc = finishline.normalize(body)
    if body.get("until") and not doc["until"]:
        raise HTTPException(400, "until is a date, YYYY-MM-DD")
    for o in body.get("outcomes") or []:
        if o.get("judge") not in finishline.JUDGES:
            raise HTTPException(400, f"judge must be one of {list(finishline.JUDGES)}")
    if found := finishline.problems(doc):
        raise HTTPException(400, "; ".join(found))
    return doc


def save(server: ServerConfig, routine_dir: Path, slug: str, name: str, body: dict) -> dict:
    """Validate and write the operator's finish line, then queue or withdraw the retirement card
    it calls for.
    """
    finishline.save(routine_dir, checked(body), now=now_iso())
    retirement.propose(server, slug, name)
    retirement.withdraw(routine_dir.parent, slug)
    return payload(routine_dir)


@router.get("/routines/{slug}/finish-line")
def get_finish_line(request: Request, slug: str) -> dict:
    return payload(routine_info(request, slug).cfg.dir)


@router.put("/routines/{slug}/finish-line")
def set_finish_line(request: Request, slug: str, body: FinishLineBody) -> dict:
    """Not guarded by an active run: no run writes this file. One already going keeps what it
    booted with.
    """
    info = routine_info(request, slug)
    out = save(server_of(request), info.cfg.dir, slug, info.cfg.name, body.model_dump())
    return {"ok": True, **out, "live_run": active_run_dir(info) is not None}
