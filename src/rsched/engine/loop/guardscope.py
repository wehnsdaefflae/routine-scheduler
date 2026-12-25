"""The SCOPE a run's once-only guards answer for, and their rebuild when a leg resumes.

A guard that promises to intervene at most ONCE keeps an in-memory ledger its layer builds
empty, so a resumed leg must rebuild it or every promise restarts. "Once" means once per RUN
for a routine — every leg is the same run — and once per REPLY for a conversation. The
TRANSCRIPT is the record: each layer rebuilds its OWN fields from the events inside the scope
(`rebuild(loop, events)`), never from a side file; this module owns the scope, the list of
layers, and the loop's own two counters of the same scope.
"""

from __future__ import annotations

from rsched.engine.assists import assist
from rsched.engine.finish import opentabs, rungs
from rsched.engine.finish.donothing import grounds_a_finish
from rsched.engine.models import substitution
from rsched.engine.observations.outcome import failure_tally_key
from rsched.engine.prompt import window
from rsched.engine.reminders import provenance
from rsched.engine.reminders import resume as reminder_ledgers
from rsched.runs import runkind

from . import hold

#: The layers holding a once-only ledger, each with a `rebuild(loop, events)`.
_LAYERS = (hold, reminder_ledgers, assist, provenance, rungs, window, substitution, opentabs)

#: The sentence the repeat warning records when it turns the grammar off for good — the
#: DECISION, which `attempt` alone cannot tell from an ordinary schema error.
_SCHEMA_OFF_MARK = "disabled for the rest of the"


def in_scope(ctx, events: list[dict]) -> list[dict]:
    """The transcript events the once-only guards answer for: all of them for a routine run,
    the current reply's for a conversation. `events` is the transcript as a resumed leg's boot
    reads it — before the leg injects anything of its own.

    A conversation leg whose transcript's last finish is authored starts a NEW reply and its
    guards start fresh — the same fact `boot` reads to frame the leg (`leg_after_authored`),
    so the guards and the words the model is given about its leg cannot disagree.
    """
    if not runkind.is_conversation(ctx):
        return events
    finishes = [i for i, e in enumerate(events) if e.get("type") == "finish"]
    if finishes and _authored(events[finishes[-1]]):
        return []           # the last reply was handed back: this leg opens the next one
    opened = max((i for i in finishes if _authored(events[i])), default=-1)
    return events[opened + 1:]


def _authored(event: dict) -> bool:
    return bool((event.get("payload") or {}).get("authored"))


def rebuild(loop, events: list[dict]) -> None:
    """Seed every once-only ledger from the events inside this leg's scope. Called by `boot`
    on a resumed leg, after `configure` built them empty — a fresh run has nothing to read.
    """
    scoped = in_scope(loop.ctx, events)
    for layer in _LAYERS:
        layer.rebuild(loop, scoped)
    # The loop's own two counters: a tally reset per leg would never reach a call's SECOND
    # failure across a restart, and a restart must not re-impose a grammar shed for good.
    loop.failures = failures_from(loop.ctx, scoped)
    if schema_off_from(scoped):
        loop._schema_off = True


def failures_from(ctx, events: list[dict]) -> dict[str, int]:
    """`{failure key: how many times it failed}` over the events of one guard scope.

    A failure is `outcome.failure_tally_key` over a paired `assistant_action` + `observation`
    of the same TURN; an observation with no action before it is skipped. The live loop's gate
    (`donothing.grounds_a_finish`) decides what counts, so a held action is not tallied here
    either. With `ctx` None a declared informational exit counts, as an unreadable source does
    in the live tally.
    """
    out: dict[str, int] = {}
    pending: dict[object, dict] = {}
    for ev in events:
        payload = ev.get("payload")
        if not isinstance(payload, dict):
            continue
        if ev.get("type") == "assistant_action":
            pending[ev.get("turn")] = payload
            continue
        if ev.get("type") != "observation":
            continue
        action = pending.pop(ev.get("turn"), None)
        if action is None or not grounds_a_finish(payload):
            continue
        if key := failure_tally_key(ctx, action, payload):
            out[key] = out.get(key, 0) + 1
    return out


def schema_off_from(events: list[dict]) -> bool:
    """Did this run already switch the provider's response format off for good? Read back
    from the `error` event that recorded the decision.
    """
    return any(ev.get("type") == "error"
               and isinstance(ev.get("payload"), dict)
               and str((ev["payload"] or {}).get("where")) == "schema"
               and _SCHEMA_OFF_MARK in str((ev["payload"] or {}).get("message") or "")
               for ev in events)
