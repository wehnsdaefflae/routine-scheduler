"""UNTRUSTED-CONTENT PROVENANCE — the third source of the pre-execution hold seam (D259).

A util that declares `ingests:` (rsched/utils/ingests.py) hands the run content from outside: a web
page, a mail, a chat. Text like that can carry instructions, and the moment they would do harm
is when the run next acts OUTWARD. So the FIRST outbound action after outside content entered
the run is HELD once (engine/loop/hold.py), with the content's origin named, and the run decides
again whether that action is its own task's or something the content asked for. Re-emitting it
runs it; one hold per guard scope, so a run that legitimately fetches and then sends pays one
turn, never one per send.

OUTBOUND is read off what already says "this acts outward", never a list of util names:

- a util VERB that sends — `send`, `post`, `push` (the same verbs the claim audit reads as a
  send attempt, readmodels/claims/claim_transport.py);
- a util or verb a permission doc RESERVES (`GrantPolicy.gated_verbs` / `gated_utils`): the
  permission layer reserves exactly the channels that reach outward — a reserved util that
  itself ingests (a browser) is a source, not a channel out;
- a `shell` command, which runs with the network open.

An outbound call never INGESTS: a send's answer is the transport's, not outside content.

The hold asks for the same four-way outcome label as a rule assist's, tallied in the same store
(`assist_stats`, key `KEY`), so whether this hold earns its turn is measured before anything
stricter — an access request — is built on it.
"""

from __future__ import annotations

from rsched.engine.loop import hold as hold_seam
from rsched.reminders import assist_stats
from rsched.utils import ingests

SOURCE = "provenance"
KIND = "provenance_hold"
#: The tally key and `remind_feedback` id — `<rule>/<id>`-shaped, so a label routes through the
#: rule-assist path (engine/assists/assist_label.py) and the tally lands beside the assists'.
KEY = "provenance/outbound"
#: Verbs that send. ONE vocabulary with the claim audit's reading of a send attempt.
SEND_VERBS = frozenset({"send", "post", "push"})


def configure(loop) -> None:
    """Nothing has entered yet: `loop.ingested` is the FIRST ingesting call, or None."""
    loop.ingested = None


def rebuild(loop, events: list[dict]) -> None:
    """A resumed leg's counterpart: the first observation inside the scope marked `ingested`."""
    loop.ingested = next(((ev.get("payload") or {})["ingested"] for ev in events
                          if ev.get("type") == "observation"
                          and isinstance((ev.get("payload") or {}).get("ingested"), dict)),
                         None)


def _verb(action: dict) -> str:
    args = action.get("args") or []
    return str(args[0]) if args and isinstance(args[0], str) else ""


def _sources(loop, name: str) -> tuple[str, ...]:
    try:
        return ingests.of_util(loop.ctx.server.libraries_home, name)
    except (OSError, ValueError):
        return ()      # an unreadable library is not evidence of outside content


def is_outbound(loop, action: dict) -> bool:
    """Does this action reach outward (the module docstring's three readings)?"""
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


def observe(loop, action: dict, obs: dict) -> None:
    """After an action ran: when it is the first util call to bring outside content in, mark
    its observation (`ingested`, the payload extension `rebuild` reads) and remember it.
    """
    if loop.ingested is not None or action.get("kind") != "util" or "exit" not in obs:
        return
    if hold_seam.is_hold(obs) or is_outbound(loop, action):
        return
    name = str(action.get("name") or "")
    if sources := _sources(loop, name):
        loop.ingested = {"util": name, "sources": list(sources), "turn": loop.ctx.turn}
        obs["ingested"] = loop.ingested


def hold(loop, action: dict, rendered: str) -> dict | None:
    """This source's answer for the shared seam: the first outbound action once outside
    content is in the run, once per guard scope.
    """
    if getattr(loop, "ingested", None) is None or hold_seam.held_before(loop, SOURCE, KEY):
        return None
    if not is_outbound(loop, action):
        return None
    hold_seam.mark_held(loop, SOURCE, KEY)
    loop.assist_owed[KEY] = loop.assist_owed.get(KEY, 0) + 1
    assist_stats.record(loop.ctx.routine.dir, KEY, "fires")
    return {"kind": KIND, "action": rendered, "ingested": dict(loop.ingested), "key": KEY}
