"""The FIRE family of the health stream's vocabulary — what became of a DUE FIRE, with what
each name means.

Split out of `src/rsched/health/health_vocab.py`, which prescribes this seam: a list in a docstring
cannot be split, a tuple can, so a family that outgrows that file moves to a module of its own
and is JOINED there. A due fire's fate is a distinct subject — it is decided before any run
exists (`daemon/runner.py`, `daemon/pause_skip.py`, `daemon/firemiss.py`,
`scheduling/gates/run_gate.py`), so every one of these rows carries an EMPTY run_id or a run that
has taken no turn. `EVENTS` below is joined into `health_vocab.EVENTS`, which stays the ONE list
every reader of `.control/health-events.jsonl` filters on — nothing reads this tuple on its own, and
`tests/test_health_events.py` still checks the joined result against the real call sites in both
directions. The LANE counterparts of three of these (`lane_fire_refused`, `lane_fire_paused`,
`lane_fire_missed`) are their own family, `src/rsched/health/health_vocab_lanes.py`.

What each event MEANS, one paragraph per event (the payload keys it carries are named there):

fire_refused: a fire produced no run. run_id empty (no run was created). Makes a routine
that goes chronically un-fired visible to audit consumers instead of only a log.info line.
WHICH refusals are logged depends on the CAUSE, not on the fire reason:

  - overrun (still active from a prior run) and draining (quiescing for a self-update restart)
    are logged for the SCHEDULED (cron) path only — a resume, trigger, manual or lane fire
    overruns legitimately and would spam the stream;
  - a STALE MODEL ROLE is logged for EVERY fire reason, because it is a broken config rather
    than a collision: no run of that routine can start until the name is fixed, and the detail
    carries the operator-facing sentence naming the role (F643, rolecatalog.roles_problem).
    Only `models.main` refuses a fire (daemon/runner.FIRE_BLOCKING_ROLES) - the loop resolves it
    on turn one, while a stale `tool_call`/`uncensored` may never be resolved at all and is
    reported by `rsched validate` rather than taking a working routine dark.

A deliberate global PAUSE is NOT this event: the scheduler skips those fires earlier — an
intentional operator action is never logged as a refusal. Nor is `enabled: false`, the
operator's own off switch.

fire_paused: a routine's own DUE fire was skipped because global scheduling is paused. routine =
the slug, run_id empty, carrying `cron` and `next_fire`, because the COST of a dropped fire is
the cron interval and not the pause. `daemon/pause_skip.py` writes it, and a scheduled lane's
`lane_fire_paused` the same way (that family: `src/rsched/health/health_vocab_lanes.py`). Nothing
makes such a fire up — nor one missed while the daemon was down (D237, the operator's ruling: a
missed fire is skipped whatever the cause), so `fire_catchup`, `lane_fire_catchup`,
`lane_catchup_declined` and `routine_catchup_declined` are retired: older rows still in the stream
are history that no reader keys on. oneshot_skipped is the same rule for a one-shot
(`daemon/schedule_once`): due while paused or while the daemon was down, it is consumed unfired;
`reason` says which.

fire_missed: a routine's own fire came due while the daemon was DOWN (`daemon/firemiss.py`,
F960) - read at boot from the fire table the previous process persisted. routine = the slug,
run_id empty, `due` the missed time. Recorded, never made up (D237); a lane's own is
`lane_fire_missed`.

fire_gate_failed: the ADMISSION gate raised, and the fire ran anyway (`daemon/run_gate.admit`).
It is the counterpart of `finish_gate_failed` at the other end of a run: a gate that cannot
establish its answer leaves the work unjudged, and the gate doctrine's own rule is that an
unestablished answer counts as WORK — so the fire is admitted and this row says the gate never
judged it. Before it, that case called `terminal(…, "failed")` and the fire was GONE: a gate
whose script argv, header or stdout protocol the author had got wrong killed every scheduled
fire of that routine, each loss visible only once a person opened the dead run, and for a
monitoring routine the default inverted the doctrine it was built on. `detail` carries the
exception, `decision: error` is still what that fire's `gate.json` records, and
`readmodels/gate_yield` still counts it in its own `errored` column — neither judged nor an
ordinary admission. A USER ABORT is not this event: a cancelled fire is `run_canceled` and
starts nothing, because somebody asked for exactly that.
"""

from __future__ import annotations

#: The fire family's event names, joined into `health_vocab.EVENTS` — read through the module
#: (`from . import health_vocab_fires`) rather than imported by value, so the ONE vocabulary a
#: reader filters on stays the joined tuple there.
EVENTS: tuple[str, ...] = (
    "fire_refused",
    "fire_paused",
    "fire_missed",
    "oneshot_skipped",
    "fire_gate_failed",
)
