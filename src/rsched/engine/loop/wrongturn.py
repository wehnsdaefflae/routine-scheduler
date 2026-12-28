"""The turn that came back WELL-FORMED AND WRONG, filed where a rate can be read.

A turn that arrives whole and is wrong is rejected, corrected and re-driven, leaving only a
transcript `error` and per-run counters. This module files it as a `wrong_turn_detected` health
row carrying turn, model and effort, so the rate is readable per (turn, model, effort).

A MEASUREMENT AND NOTHING ELSE: no effort, model, retry or routing changes here. ONE ROW PER
(reason, turn), with no cooldown — a rate suppressed by the hour is not a rate.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from rsched.engine.actions.canon import canon
from rsched.health.log import log_health_event
from rsched.health.stream import health_records
from rsched.redaction.commandscreen import screened_capped, screened_tail

if TYPE_CHECKING:                                  # pragma: no cover - typing only
    from .run_context import RunContext

#: The health event this module files: in `health.vocab.EVENTS`, deliberately without a
#: repeat cooldown.
EVENT = "wrong_turn_detected"

#: The `reason` vocabulary — failures the engine ALREADY DETECTS:
#: `schema_rejected` a reply that is not a valid action (unparseable, schema-invalid, or
#: refused by a per-kind, capability or grant check); `repeat_invalid` a correction that taught
#: nothing (the identical invalid reply, or a rejection already earned at an earlier turn);
#: `attempts_exhausted` every schema attempt spent with no action accepted; `action_repeat` a
#: schema-VALID action repeated at the warned streak; `action_cycle` and `varied_failures` the
#: shapes the identical streak cannot see (`repetition.py`).
#: Held at the CALL SITES, not here: `record` is best-effort and swallows what it raises, so a
#: refusal inside it would drop the row instead of refusing the value
#: (`tests/policy/test_declared_vocabularies.py`).
REASONS = ("schema_rejected", "repeat_invalid", "attempts_exhausted", "action_repeat",
           "action_cycle", "varied_failures")


def _already_filed(routines_home: Path, run_id: str, reason: str, turn: int) -> bool:
    """Whether this run already has a row for this (reason, turn) — read back from the stream,
    since a resumed leg is a new process.

    Fails OPEN: trouble reading the stream files the event.
    """
    if not run_id:
        return False
    try:
        return any(rec.get("event") == EVENT and rec.get("run_id") == run_id
                   and rec.get("reason") == reason and rec.get("turn") == turn
                   for rec in reversed(health_records(Path(routines_home))))
    except Exception:
        return False


def specimen(action: object) -> str | None:
    """The bounded `action_line` for a row — the rejected action's canonical one-line rendering,
    or None when the turn produced no action object at all.

    None is what `health.log.log_health_event` DROPS, so a turn that came back as prose
    carries no field rather than a null every reader has to handle. The rendering itself is
    `commandscreen.screened_capped`, which screens stored credentials and then caps —
    this row outlives the specimen it describes, so it may not carry an unbounded one.
    """
    if not isinstance(action, dict):
        return None
    return screened_capped(canon(action)) or None


def evidence(action: object) -> str | None:
    """The END of the rejected action, bounded — what `specimen` cut off, or None.

    The row exists so a refusal can be judged without the run directory, and for the class
    that dominates this stream it could not be: an `ask_user` card refused for a missing
    recommendation is a median 1,602 characters whose missing part belongs AFTER the options,
    so the first 200 characters can never contain the evidence. Worse, the rejected attempt
    survives nowhere else — the transcript keeps the CORRECTED retry — and retention had
    already deleted 6 of 25 such runs by the time anyone asked (F1090).

    A SECOND field rather than a wider `action_line`, because that one is a match target for
    reminder regexes and rule triggers: raising its cap changes what every future pattern
    sees. None for an action short enough that the specimen already holds it whole.
    """
    if not isinstance(action, dict):
        return None
    return screened_tail(canon(action)) or None


def record(ctx: RunContext, reason: str, *, turn: int, detail: str = "",
           streak: int | None = None, action: object = None,
           wire_schema: bool | None = None) -> None:
    """File one `wrong_turn_detected` row for this (reason, turn) — a MEASUREMENT, never a
    behaviour change.

    `turn` is the turn the wrongness belongs to: the turn being composed for a schema failure,
    the landed turn for a repeated action. Best-effort: a measurement must never cost the turn
    it measures.

    `action` is the WRONG action itself, filed as the bounded `action_line` specimen: the row
    is durable and the transcript it describes is not. Bounded HERE rather than at each call
    site, so no caller can forget it.

    `wire_schema` is whether the attempt was served under a provider-enforced grammar — with
    one the contract itself admitted the reply, without one the model had only the prompt, and
    the two populations are not comparable. None (nothing knows) is dropped rather than
    written, so a row without the field reads as unmeasured and never as False.
    """
    try:
        home = Path(ctx.server.routines_home)
        run_id = ctx.run_id
        if _already_filed(home, run_id, reason, turn):
            return
        log_health_event(
            home, EVENT,
            routine=ctx.routine.slug, run_id=run_id,
            detail=f"turn {turn}: {detail}" if detail else f"turn {turn}: {reason}",
            reason=reason, turn=turn, streak=streak, action_line=specimen(action),
            action_evidence=evidence(action),
            model=ctx.main_model or None,
            effort=ctx.routine.efforts.get("main") or None,
            wire_schema=wire_schema)
    except Exception:
        return
