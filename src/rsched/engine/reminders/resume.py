"""The reminder layer's two per-scope ledgers, rebuilt from a transcript on a resumed leg.

`ReminderState.owed` (fires still awaiting their ONE label) and `.replayed` (finish payloads
already applied) are rebuilt beside the hold ledger (`engine/loop/guardscope.py`), so a label for
a hold from before a restart still lands. Nothing extra is recorded: a hold is its observation
and a label rides its action. The rebuild keeps the live ORDER: a non-finish action's label
settles after its own observation, a finish's once per payload before the gate, and an action the
reserved finish turn refused applied no side fields.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.engine.actions.chain import RESERVED_REFUSAL

from .fields import feedback_entries, replay_key

if TYPE_CHECKING:
    from rsched.engine.loop.loop import EngineLoop

    from .layer import ReminderState


def rebuild(loop: EngineLoop, events: list[dict]) -> None:
    """Re-seed both ledgers from the events inside the guard scope."""
    state = loop.reminders
    state.replayed, state.owed = set(), {}
    pending: tuple[object, dict] | None = None    # (turn, non-finish action) until observed
    finish_op = ""                                # the replay key of the last finish's `remind`
    for ev in events:
        payload = ev.get("payload") or {}
        if ev.get("type") == "assistant_action":
            pending = None
            if payload.get("kind") != "finish":
                pending = (ev.get("turn"), payload)
            else:
                # field by field, as `ops.apply_ops` applies them: a re-driven finish carrying
                # the same label again counts it once
                fresh = {f: key for f in ("remind_feedback", "remind") if payload.get(f)
                         and (key := replay_key(f, payload[f])) not in state.replayed}
                state.replayed.update(fresh.values())
                finish_op = fresh.get("remind", "")
                if "remind_feedback" in fresh:
                    _label(state, payload)
        elif ev.get("type") == "observation" and payload.get("asked_back"):
            state.replayed.discard(finish_op)     # an asked-back op was not applied
        elif ev.get("type") == "observation" and pending and ev.get("turn") == pending[0]:
            if payload.get("kind") == "reminder_hold":
                for hit in payload.get("reminders") or []:
                    state.owe_label(str(hit.get("id") or ""))
            if payload.get("reason") != RESERVED_REFUSAL:
                _label(state, pending[1])
            pending = None
    state.owed = {rid: n for rid, n in state.owed.items() if n > 0}


def _label(state: ReminderState, action: dict) -> None:
    """Settle one action's labels as `ops` settled them: against a fire still owed, or not at
    all.
    """
    for entry in feedback_entries(action.get("remind_feedback")):
        if isinstance(entry, dict):
            state.settle_label(str(entry.get("id") or ""))
