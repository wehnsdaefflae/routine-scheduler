"""UNTRUSTED-CONTENT provenance — the third source of the pre-execution hold seam.

Text a util fetched from outside (`ingests:`, rsched/utils/ingests.py) can carry instructions,
and they do harm when the run next acts OUTWARD. So the FIRST outbound action after such content
entered is held once per guard scope, naming where the content came from; re-emitting it runs
it. OUTBOUND is read off what already says so, never a list of util names: a verb that sends, a
util or verb a permission doc reserves, or a `shell` command, which has the network. The hold is
labelled and tallied like a rule assist's, so whether it earns its turn is measured.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.engine.loop import hold as hold_seam
from rsched.reminders import assist_stats
from rsched.utils import ingests

if TYPE_CHECKING:
    from rsched.engine.loop.loop import EngineLoop

SOURCE = "provenance"
KIND = "provenance_hold"
#: The tally key and `remind_feedback` id — `<rule>/<id>`-shaped, so a label routes through the
#: rule-assist path (engine/assists/assist_label.py) and the tally lands beside the assists'.
KEY = "provenance/outbound"
#: Verbs that send. ONE vocabulary with the claim audit's reading of a send attempt.
SEND_VERBS = frozenset({"send", "post", "push"})


def configure(loop: EngineLoop) -> None:
    """Nothing has entered yet: `loop.ingested` is the FIRST ingesting call, or None."""
    loop.ingested = None


def rebuild(loop: EngineLoop, events: list[dict]) -> None:
    """A resumed leg's counterpart of `configure`: the first observation marked `ingested`."""
    loop.ingested = next(((ev.get("payload") or {})["ingested"] for ev in events
                          if ev.get("type") == "observation"
                          and isinstance((ev.get("payload") or {}).get("ingested"), dict)),
                         None)


def _verb(action: dict) -> str:
    """A util call's verb: its first argument."""
    args = action.get("args") or []
    return str(args[0]) if args and isinstance(args[0], str) else ""


def _sources(loop: EngineLoop, name: str) -> tuple[str, ...]:
    """The kinds of outside content this util declares it brings in."""
    try:
        return ingests.of_util(loop.ctx.server.libraries_home, name)
    except (OSError, ValueError):
        return ()      # an unreadable library is not evidence of outside content


def is_outbound(loop: EngineLoop, action: dict) -> bool:
    """Does this action reach outward? A reserved util that itself ingests (a browser) is a
    source, not a channel out.
    """
    kind = action.get("kind")
    if kind == "shell":
        return True
    if kind != "util":
        return False
    name, verb = str(action.get("name") or ""), _verb(action)
    if verb in SEND_VERBS:
        return True
    grants = loop.ctx.grants
    if grants is None:
        return False
    if verb and verb in grants.gated_verbs.get(name, {}):
        return True
    return name in grants.gated_utils and not _sources(loop, name)


def observe(loop: EngineLoop, action: dict, obs: dict) -> None:
    """After an action ran: when it is the first util call to bring outside content in, mark
    its observation (`ingested`, the payload extension `rebuild` reads) and remember it. An
    outbound call never ingests: a send's answer is the transport's.
    """
    if loop.ingested is not None or action.get("kind") != "util" or "exit" not in obs:
        return
    if hold_seam.is_hold(obs) or is_outbound(loop, action):
        return
    name = str(action.get("name") or "")
    if sources := _sources(loop, name):
        loop.ingested = {"util": name, "sources": list(sources), "turn": loop.ctx.turn}
        obs["ingested"] = loop.ingested


def hold(loop: EngineLoop, action: dict, rendered: str) -> dict | None:
    """This source's answer for the shared seam: the first outbound action once outside
    content is in the run, once per guard scope.
    """
    if loop.ingested is None or hold_seam.held_before(loop, SOURCE, KEY):
        return None
    if not is_outbound(loop, action):
        return None
    hold_seam.mark_held(loop, SOURCE, KEY)
    loop.assist_owed[KEY] = loop.assist_owed.get(KEY, 0) + 1
    assist_stats.record(loop.ctx.routine.dir, KEY, "fires")
    return {"kind": KIND, "action": rendered, "ingested": dict(loop.ingested), "key": KEY}
