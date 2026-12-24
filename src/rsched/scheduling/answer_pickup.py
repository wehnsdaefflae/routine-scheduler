"""Who reads an answered question, and when — or that no run ever will.

An answer waits in the asking directory's inbox for a RUN to read it. `pickup_of` names that
reader for one waiting answer: `live` (an active run drains it at its next turn boundary),
`scheduled` + `at` (the routine's next fire: its cron, its lane's or an armed one-shot),
`trigger` (no clock, but an event trigger can start it), or `never` + `why` — said only when
KNOWN: a clock the scheduler has not computed yet answers None, never `never`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import TypedDict

from rsched.config import ServerConfig
from rsched.core.paths import read_json
from rsched.messages import answerfile
from rsched.runs import registry

from . import schedule_once


class Pickup(TypedDict, total=False):
    """The reader of one waiting answer: `at` rides `scheduled`, `why` rides `never`."""

    state: str
    at: str
    why: str


class WaitingAnswer(TypedDict):
    """One answer filed and not yet consumed. `since` is the answer file's mtime; `held` is
    why it waits for the operator, "" when a run may read it.
    """

    home: str
    slug: str
    qid: str
    since: float
    held: str


#: Why nothing reads an answer left in a home whose runs are never fired again.
_DONE = {"conversations": "the conversation has finished, and nothing resumes it",
         "background": "the background task has finished"}


def _one_shot(routines_home: Path, slug: str) -> datetime | None:
    """The earliest armed one-shot for `slug`, or None."""
    times = []
    for path in schedule_once.pending_requests(routines_home, slug):
        try:
            times.append(schedule_once.parse_fire_at(
                str(schedule_once.read_request(path).get("fire_at") or "")))
        except ValueError:
            continue
    return min(times, default=None)


def routine_pickup(info: registry.RoutineInfo | None, lane: dict | None, *,
                   own: datetime | None, lane_at: datetime | None,
                   one_shot: datetime | None) -> Pickup | None:
    """When a routine with no live run next reads its inbox; None when it cannot be told.
    `own` and `lane_at` are the scheduler's computed next fires, None while it has none.
    """
    if info is None:
        return None
    if not info.fireable:
        why = "the routine reached its finish line" if info.retired else "the routine is off"
        return {"state": "never", "why": why}
    clock = lane_at if lane is not None else own
    if clock is None and (info.cfg.cron if lane is None else not lane.get("paused")):
        return None   # a clock exists that the scheduler has not computed yet: unknown
    at = min((t for t in (clock, one_shot) if t is not None), default=None)
    if at is not None:
        return {"state": "scheduled", "at": at.isoformat()}
    if info.cfg.triggers:
        return {"state": "trigger"}
    if lane is not None and lane.get("paused"):
        return {"state": "never", "why": f"its lane “{lane.get('name')}” is paused"}
    return {"state": "never", "why": "the routine has no schedule, lane or trigger"}


def pickup_of(server: ServerConfig, home: str, slug: str, *,
              next_fires: dict[str, datetime], lane_next_fires: dict[str, datetime],
              is_active: Callable[[str, str], bool], lane_of: dict[str, dict],
              held: str = "") -> Pickup | None:
    """Who reads an answer waiting in `home`/`slug`, and when; None when it cannot be told.

    A HELD answer (`answerfile.HELD`, its reason passed as `held`) has no reader until the
    operator delivers it, whatever the routine's clock says.
    """
    if held:
        return {"state": "never", "why": held}
    if is_active(home, slug):
        return {"state": "live"}
    if home != "routines":
        return {"state": "never", "why": _DONE[home]}
    lane = lane_of.get(slug)
    return routine_pickup(
        registry.info(server, server.routines_home, slug), lane,
        own=next_fires.get(slug),
        lane_at=lane_next_fires.get(lane["id"]) if lane else None,
        one_shot=_one_shot(server.routines_home, slug))


def waiting_answers(server: ServerConfig) -> Iterator[WaitingAnswer]:
    """Every answer filed and not yet consumed, in every home.

    Waiting means the inbox answer file AND its pending question record both exist — exactly
    the pair a run's consumption removes.
    """
    for home, root in (("routines", server.routines_home),
                       ("conversations", server.conversations_home),
                       ("background", server.background_home)):
        if root is None or not root.is_dir():
            continue
        for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
            pending = d / "questions" / "pending"
            for answer in sorted((d / "inbox").glob("answer-*.json")):
                qid = answer.name.removeprefix("answer-").removesuffix(".json")
                if (pending / f"{qid}.json").is_file():
                    yield {"home": home, "slug": d.name, "qid": qid,
                           "since": answer.stat().st_mtime,
                           "held": answerfile.held(read_json(answer))}
