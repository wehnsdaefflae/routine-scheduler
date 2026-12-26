"""What can still come of a decision row, stamped on the row: who will read an answer no run has
consumed yet (`pickup`), and whether a proposed config patch can be applied at all.

Both are judged when the page is read, because what was true when the question was filed stops
being true without the record changing: a routine is switched off or deleted, a vocabulary
moves. Rows are COPIED, never stamped in place.
"""

from __future__ import annotations

from typing import Any

from rsched.config import ServerConfig
from rsched.fleet import lanes
from rsched.messages import patchreceipt, withdraw
from rsched.runs import registry
from rsched.scheduling.answer_pickup import pickup_of
from rsched.settings import config_bridge

from .catalog import HOME_NAMES, home_kind

#: True on a proposal whose target routine the home no longer holds: its apply would 404.
TARGET_GONE = "config_target_gone"
#: Why the apply would refuse a proposal's stored body, in the filing check's own words.
PATCH_UNFIT = "config_patch_unfit"


def annotate(state: Any, items: list[dict]) -> list[dict]:
    """`items` with each proposal's fitness stamps, and a `pickup` on every answered row no run
    has consumed. `state` is the web app's; without its scheduler and runner no pickup is said.
    """
    server = state.server
    items = _patches_unfit(server, _targets_gone(server, items))
    sched, runner = getattr(state, "scheduler", None), getattr(state, "runner", None)
    if sched is None or runner is None or not any(_in_flight(q) for q in items):
        return items
    lane_of = lanes.scheduled_lane_by_member(server.routines_home)
    out = []
    for q in items:
        pick = pickup_of(server, HOME_NAMES[home_kind(q)], str(q.get("routine") or ""),
                         next_fires=sched.next_fires, lane_next_fires=sched.lane_next_fires,
                         is_active=runner.is_active, lane_of=lane_of,
                         held=str(q.get("held") or "")) if _in_flight(q) else None
        out.append({**q, "pickup": pick} if pick else q)
    return out


def fitness(server: ServerConfig, question: Any) -> Any:
    """The question a live run waits on, with the stamps its card on the Decisions page carries, so
    the panel on the run's own page offers an apply only when one can work.
    """
    if not isinstance(question, dict) or not question.get("config_patch"):
        return question
    return _patches_unfit(server, _targets_gone(server, [question]))[0]


def _in_flight(q: dict) -> bool:
    return bool(q.get("answered")) and not q.get("settled")


def _targets_gone(server: ServerConfig, items: list[dict]) -> list[dict]:
    """`items` with `TARGET_GONE` on every proposal for a routine that is no longer installed,
    answered or not: the operator meets its button either way.
    """
    named = {str(q.get("config_target") or "") for q in items} - {""}
    if not named:
        return items
    gone = named - set(registry.scan(server))
    return [{**q, TARGET_GONE: True} if str(q.get("config_target") or "") in gone else q
            for q in items]


def _awaits_ruling(q: dict) -> bool:
    """Whether the row's card would still offer to apply its patch."""
    return (isinstance(q.get("config_patch"), dict) and bool(q["config_patch"])
            and not q.get("meta") and not q.get(TARGET_GONE) and not q.get(withdraw.WITHDRAWN)
            and q.get(patchreceipt.APPLIED) is not True and not q.get(patchreceipt.DISMISSED))


def _patches_unfit(server: ServerConfig, items: list[dict]) -> list[dict]:
    """`items` with `PATCH_UNFIT` on every patch still awaiting a ruling that the apply would
    refuse — judged by the filing check itself, so a card offers apply exactly when it can work.
    """
    out = []
    for q in items:
        why = ""
        if _awaits_ruling(q):
            body = {k: v for k, v in q["config_patch"].items() if k != "routine"}
            why = config_bridge.standing_problem(server, body, str(q.get("config_target") or ""),
                                                 conversation=bool(q.get("conversation")))
        out.append({**q, PATCH_UNFIT: why} if why else q)
    return out
