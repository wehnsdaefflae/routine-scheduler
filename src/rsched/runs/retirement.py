"""RETIREMENT: the one Decisions card a routine gets once its finish line (`finishline.py`) is
reached.

Retirement writes no config. That a retired routine stops firing is DERIVED from its finish line
(`registry.RoutineInfo.retired`); making it permanent is a click on this card — approving writes
`enabled: false`, declining reopens the outcomes. The card is queued once, by whichever party
completed the line: a run's checked accounting, the calendar (from the scheduler's tick) or the
operator's own save; a save that un-reaches the line withdraws it.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Protocol

from rsched.config import RoutineConfig, ServerConfig
from rsched.messages import pending

from . import finishline
from .transcript import Transcript

log = logging.getLogger("rsched.runs.retirement")

#: The pending record's kind. On disk, so it keeps the name it was given.
KIND = "goal-reached"


class _FinishingRun(Protocol):
    """What `maybe_propose_retirement` reads of the engine's run context."""

    @property
    def depth(self) -> int: ...
    @property
    def server(self) -> ServerConfig: ...
    @property
    def routine(self) -> RoutineConfig: ...
    @property
    def run_id(self) -> str: ...
    @property
    def transcript(self) -> Transcript: ...


def _already_queued(routines_home: Path, slug: str) -> bool:
    """Is a retirement card for this routine already on the Decisions page? A reached finish
    line stays reached, so without this every tick and every run would file another.
    """
    return any(r.get("kind") == KIND and r.get("routine") == slug
               for r in pending.load_all(routines_home))


def propose(server: ServerConfig, slug: str, name: str, *, run_id: str = "") -> str:
    """Queue the one retirement card for a routine whose finish line is reached. Returns its id,
    or "" when the line is not reached, a card is already queued, or `slug` is no routine.
    """
    routines_home = server.routines_home
    routine_dir = Path(routines_home) / slug
    doc = finishline.load(routine_dir)
    why = finishline.reached(doc)
    if not why or not (routine_dir / "routine.yaml").is_file() \
            or _already_queued(routines_home, slug):
        return ""
    try:
        rec = pending.queue(
            server, kind=KIND, routine=slug, run_id=run_id,
            fields={"outcomes": [{k: o[k] for k in ("id", "text", "judge", "date", "status",
                                                    "evidence", "met_run", "disputed")}
                                 for o in doc["outcomes"]],
                    "until": doc["until"], "why": why},
            summary=f"{name or slug} reached its finish line — {why}. It has stopped running; "
                    "retire it, or reopen the finish line to keep it going.")
    except OSError as exc:
        log.warning("goal-reached: could not queue a retirement card for %s: %s", slug, exc)
        return ""
    log.warning("goal-reached: %s reached its finish line (%s) — scheduling stopped, card %s",
                slug, why, rec["id"])
    return str(rec["id"])


def withdraw(routines_home: Path, slug: str) -> list[str]:
    """Drop the retirement card of a routine whose finish line is no longer reached (its date
    moved or an outcome reopened). Returns the ids dropped.
    """
    if finishline.goal_reached(Path(routines_home) / slug):
        return []
    dropped = [str(r["id"]) for r in pending.load_all(routines_home)
               if r.get("kind") == KIND and r.get("routine") == slug]
    for pid in dropped:
        pending.drop(routines_home, pid)
    return dropped


def maybe_propose_retirement(ctx: _FinishingRun) -> str:
    """For a top-level run whose finish just recorded a newly met outcome: queue the card when
    that completed the finish line, and note it in the transcript. Returns the card id or "".
    """
    if ctx.depth > 0:
        return ""
    card = propose(ctx.server, ctx.routine.slug, ctx.routine.name, run_id=ctx.run_id)
    if card:
        ctx.transcript.event("stopping_update", {"goal_reached": True, "run_id": ctx.run_id,
                                                 "proposal": card})
    return card
