"""The turn that came back WELL-FORMED AND WRONG, filed where a rate can be read (R2652).

`engine/models/degrade.py`'s nets fire on a turn that failed to ARRIVE; a turn that arrives whole
and is WRONG is rejected, corrected and re-driven, leaving only a transcript `error` and per-run
counters. This module files it as a health row carrying turn, model and effort, so the rate is
readable per (turn, model, effort).

THIS IS A MEASUREMENT AND NOTHING ELSE: no effort, model, retry or routing changes. A cascade
behind the trigger must be justified by the measured rate. `tests/test_wrong_turn_event.py`
holds that line (a static guard, and identical resolution with and without a trigger).

THE TRIGGERS are failures the engine ALREADY DETECTS:

* `schema_rejected` — a reply that is not a valid action (unparseable, schema-invalid, or
  refused by a per-kind, capability or grant check).
* `repeat_invalid` — a correction that taught NOTHING: the IDENTICAL invalid reply inside one
  turn, or a rejection message already earned at an earlier turn (`engine/schemamemo.recall`).
* `attempts_exhausted` — every schema attempt spent with no action accepted; the run fails.
* `action_repeat` — a schema-VALID action repeated at the streak the engine already warns at
  (`loop.REPEAT_WARN`).
* `action_cycle` and `varied_failures` — the shapes the identical streak cannot see
  (`engine/loop/loopshape.py`), warned once per onset.

ONE ROW PER (reason, turn): a turn rejected three times is one wrong turn; per-attempt detail is
on the transcript. No COOLDOWN — a rate suppressed by the hour is not a rate, and
`health.vocab.BLOCKED_EVENTS` folds count rows. The latch is read back from the stream (the
one memoized reader), since a resumed leg is a new process.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:                                  # pragma: no cover - typing only
    from .run_context import RunContext

#: The health event this module files. In the machine-checked `health.vocab.EVENTS` and
#: in `health.vocab.BLOCKED_EVENTS`; deliberately NOT in `REPEAT_COOLDOWN_HOURS`.
EVENT = "wrong_turn_detected"

#: The `reason` vocabulary, as the module docstring defines each; kept distinguishable.
REASONS = ("schema_rejected", "repeat_invalid", "attempts_exhausted", "action_repeat",
           "action_cycle", "varied_failures")

#: The identical-action streak at which a repeat is filed — the engine's own warn streak,
#: pinned equal to `loop.REPEAT_WARN` by `tests/test_wrong_turn_event.py`.
WARN_STREAK = 3


def _already_filed(routines_home: Path, run_id: str, reason: str, turn: int) -> bool:
    """Whether this run already has a row for this (reason, turn).

    Fails OPEN: trouble reading the stream files the event.
    """
    if not run_id:
        return False
    try:
        from rsched.health.stream import health_records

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
    from rsched.engine.actions.actionschema import canon
    from rsched.redaction.commandscreen import screened_capped

    return screened_capped(canon(action)) or None


def record(ctx: RunContext, reason: str, *, turn: int, detail: str = "",
           streak: int | None = None, action: object = None,
           wire_schema: bool | None = None) -> None:
    """File one `wrong_turn_detected` row for this (reason, turn) — a MEASUREMENT, never a
    behaviour change.

    `turn` is the turn the wrongness belongs to: the turn being composed for a schema failure,
    the landed turn for a repeated action. Best-effort: a measurement must never cost the turn
    it measures.

    `action` is the WRONG action itself, filed as the bounded `action_line` specimen (see
    `specimen`). The row is durable and the action is not: the rejected action lives only on
    the run's transcript, which retention deletes with the run directory, so a study of this
    corpus could recover a specimen for a fifth of the rows it counted. The rendering is
    bounded HERE rather than at each call site, the way `health.log` applies the repeat
    cooldown, so no caller can forget either half.

    `wire_schema` is whether the attempt was served under a provider-enforced grammar. A
    rejection means two different things on the two sides of it: with a grammar the contract
    itself admitted the reply, without one the model had only the prompt — and the two
    populations are not comparable. The caller passes it because only the call site holds the
    endpoint; None is the honest answer where nothing knows, and is dropped rather than
    written, so a row without the field reads as unmeasured and never as False.
    """
    try:
        home = Path(ctx.server.routines_home)
        run_id = ctx.run_id
        if _already_filed(home, run_id, reason, turn):
            return
        from rsched.health.log import log_health_event

        log_health_event(
            home, EVENT,
            routine=ctx.routine.slug, run_id=run_id,
            detail=f"turn {turn}: {detail}" if detail else f"turn {turn}: {reason}",
            reason=reason, turn=turn, streak=streak, action_line=specimen(action),
            model=ctx.main_model or None,
            effort=ctx.routine.efforts.get("main") or None,
            wire_schema=wire_schema)
    except Exception:
        return
