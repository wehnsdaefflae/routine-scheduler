"""The engine turn loop — the workflow-as-harness core.

Turn cycle, spelled out in order in `EngineLoop.run`: abort → budget check (the reserved
finish turn) → the turn boundary (pause gate, control.json switches, inbox drain, finished
children, boundary assists, a landed archive) → one completion (schema-validated, ≤2 retries —
completion.py; the compaction gate runs where serving.py adopts a model) → the turn lands →
the fail-fast verdicts → the finish gate, or dispatch → observation. Which handler owns
which kind is actionroute.py
(ask_user in interact.py, library authoring in authoring.py, the effect kinds in
executor.dispatch). Construction is loopsetup.py; the initial message list (kickoff or resume
rehydration) boot.py; the between-turn feeds control.py and switches.py; the run's nudges
loopnudge.py; how a run ends — finish/verdicts.py and the one close-out, finish/closeout.py; the
top-level entry (run_routine) runtime.py. Sub-workflows run in parallel threads (subruns.py) and
never outlive the parent.
"""

from __future__ import annotations

import json
import threading
from collections import deque
from typing import Any

from rsched.endpoints.base import EndpointError
from rsched.engine.actions import actionroute, chain, eventmarks, sidefields
from rsched.engine.actions.actionschema import brief_value
from rsched.engine.actions.replyactions import unexecuted_note, unexecuted_row
from rsched.engine.assists import assist
from rsched.engine.background import background
from rsched.engine.context.compaction import turn_record
from rsched.engine.files import mediaops
from rsched.engine.finish import closeout, donothing, finishstands, verdicts
from rsched.engine.finish.verdicts import SCHEMA_STORM_TURNS
from rsched.engine.models.completion import MAX_SCHEMA_ATTEMPTS, next_action
from rsched.engine.observations.outcome import failure_tally_key
from rsched.engine.observations.render import live_observation, with_tails
from rsched.engine.oversight.ladder import at_boundary as _ladder_at_boundary
from rsched.engine.prompt import tails
from rsched.engine.reminders import remind
from rsched.library.assists import Assist
from rsched.redaction import commandscreen

from . import archival, hold, loopnudge, loopsetup
from .boot import boot
from .control import (
    _ABORT,
    RunAborted,
    announce_finished_subruns,
    announce_started_subruns,
    drain_injections,
    pause_gate,
)
from .loopconst import POLL_S
from .loopnudge import REPEAT_FAIL
from .run_context import RunContext
from .switches import (
    apply_config_change,
    apply_deliberation_switch,
    apply_model_switch,
    apply_rule_additions,
    apply_rule_drop,
)

REPEAT_WARN = 3
# MAX_SCHEMA_ATTEMPTS and RunAborted are NOT re-exported: import them from completion / control.
__all__ = ["POLL_S", "REPEAT_FAIL", "REPEAT_WARN", "EngineLoop"]


class EngineLoop:
    """The turn loop — the heart of a run: each turn, budgets → pause gate → injected messages
    → finished subruns → ONE valid JSON action (≤2 schema retries) → dispatch → observation,
    until `finish`. `resume=True` rehydrates a prior transcript and continues it.
    """

    # Filled in by `loopsetup.configure` — declared so the class says what an EngineLoop HOLDS.
    _archival: Any
    _challenged: set[str]
    _evict_owed: Any
    _evict_warned: Any
    _budget_spent: Any
    _finish_reserved: Any
    _hist_note_countdown: Any
    _hist_rel: Any
    _history_active: Any
    _history_note: Any
    _last_compact_after: Any
    _stage_mark: Any
    _recall_after: Any
    _recalled: set[str]
    _last_config_ts: Any
    _last_deliberation_ts: Any
    _last_rules_ts: Any
    _last_rule_drop_ts: Any
    _last_switch_ts: Any
    _schema_off: Any
    _schema_storm_streak: Any
    _shed_schema_turns: Any
    _sheds: Any
    _token_ratio: Any
    abort_event: Any
    action_schema: Any
    admin_leg: Any
    allowed_tools: Any
    assist_finish_deferred: Any
    assist_undo_points: Any
    assist_user_replies: Any
    assists: Any
    assists_fired: set[str]
    base_grants: Any
    consumed_dir: Any
    ctx: Any
    dialog_qids: dict[tuple[str, str], str]
    executed_actions: Any
    executed_kinds: set[str]
    final_summary: Any
    grants: Any
    holds: set[tuple[str, str]]
    instruction: Any
    leg_after_authored: Any
    leg_commands: Any
    leg_prose: Any
    messages: list[dict]
    reminder_nudge: Any
    reminder_owed: Any
    reminder_pending: Any
    reminder_replayed: set[str]
    reminder_asked_back: bool
    reminders: Any
    reminders_level: Any
    repeat_hashes: deque[str]
    resume: Any
    subruns: Any
    turn_records: list[dict]
    unexecuted: list[dict]
    chain_queue: list[dict]
    chain_run: int
    chain_seen: set[str]
    chain_opening: set[str] | None
    failures: dict[str, int]
    util_reminder: Any
    workflow_body: Any

    def __init__(self, ctx: RunContext, workflow_body: str, instruction: str,
                 abort_event: threading.Event | None = None,
                 allowed_tools: list[str] | None = None, resume: bool = False):
        loopsetup.configure(self, ctx, workflow_body, instruction, abort_event,
                            allowed_tools, resume)

    def _aborted(self) -> bool:
        return _ABORT["flag"] or self.abort_event.is_set()

    # --- lifecycle ---------------------------------------------------------------

    def run(self) -> str:
        """Drive the run to its end and return its status.

        The turn cycle's ORDER is written down here and nowhere else; each step's body lives in
        a method named for it.
        """
        ctx = self.ctx
        try:
            boot(self)
            if (ctx.depth == 0 and self.leg_after_authored
                    and self.leg_commands and not self.leg_prose):
                return closeout.exit_commands_only(self)
            while True:
                if self._aborted():
                    raise RunAborted
                if spent := ctx.budget_spent():
                    if self._finish_reserved:
                        return self._finish_run(
                            "partial", f"Run stopped by the engine: {spent['message']}. "
                                       "Progress so far is in the transcript.")
                    loopnudge.reserve_finish(self, spent)
                self._turn_boundary()
                retries_before = ctx.schema_retries
                action, usage = next_action(self)
                # Book the spend IMMEDIATELY: tokens burned by failed schema attempts or a
                # turn preempted by abort are real spend even when no action lands.
                ctx.add_usage(usage)
                if self._aborted():
                    raise RunAborted  # a kill during the completion preempts the action
                if action is None:
                    return self._finish_run(
                        "failed", verdicts.no_action_verdict(ctx, MAX_SCHEMA_ATTEMPTS))
                self._land(action, usage)
                streak = loopnudge.repeat_streak(self, action)
                if verdict := self._fail_fast(action, retries_before, streak):
                    return self._finish_run("failed", verdict)
                # Every action this ONE reply wrote, in order, inside this turn
                # (engine/actions/chain.py).
                if (outcome := chain.take_turn(self, action, streak)) is not None:
                    return outcome
        except RunAborted:
            return closeout.aborted(self)   # names the ACTOR that stopped it (F751)
        except EndpointError as exc:
            self.ctx.transcript.event("error", {"where": "endpoint", "message": str(exc)})
            return self._finish_run("failed", verdicts.endpoint_verdict(self.ctx, exc))
        finally:
            if self.ctx.depth == 0:
                self.ctx.transcript.close()

    # --- the steps of one turn, in the order `run` takes them ----------------------

    def _turn_boundary(self) -> None:
        """Everything that happens BETWEEN two turns: the pause gate, the control.json
        switches, the user's messages, started and finished children, rule assists and a
        landed archive. Each only appends to the message list — it never rewrites it.
        """
        pause_gate(self, poll_s=POLL_S)
        # The escalation ladder (opt-in, engine/oversight/ladder.py) runs before the inbox drain, so
        # a due rung's directive is drained below as ordinary freight.
        _ladder_at_boundary(self)
        apply_model_switch(self)
        apply_deliberation_switch(self)
        apply_rule_additions(self)
        apply_rule_drop(self)
        apply_config_change(self)
        drain_injections(self)
        announce_finished_subruns(self)
        announce_started_subruns(self)   # the `spawn` point: once per child, its row in hand
        assist.at_boundary(self)     # rule assists whose moment arrived, as ENGINE NOTEs
        archival.collect(self)       # a background archival landed since the last turn
        background.collect(self)     # backgrounded actions whose observation has landed

    def _land(self, action: dict, usage: dict | None = None, *, chained: bool = False) -> None:
        """The accepted action becomes the turn: counted, recorded with its phase (and an alias
        spelling, kindaliases), its note filed, appended as the model's message, remembered.

        Inside the SAME turn, the counter not advancing: a CHAINED element (its event names it,
        spend on the reply's first), and the retry a USAGE REFUSAL paid for (chain.py, D340).
        """
        ctx = self.ctx
        if not chained and not chain.spend_retry_credit(self):
            ctx.turn += 1
        # D317: the RECORD is screened for credentials, the action itself is not (commandscreen)
        ctx.transcript.event("assistant_action", commandscreen.screened_action(action),
                             turn=ctx.turn, usage=usage,
                             **({"chained": self.chain_run} if chained else {}),
                             **({"phase": ctx.phase} if ctx.phase else {}),
                             **eventmarks.of(action))
        sidefields.land(self, action)   # note filed, role swap applied: turn-free, best-effort
        self.messages.append({"role": "assistant",
                              "content": json.dumps(action, ensure_ascii=False)})
        self.turn_records.append(turn_record(ctx.turn, action))

    def _fail_fast(self, action: dict, retries_before: int, streak: int) -> str | None:
        """The verdict that ends a run the model is no longer steering, or None.

        D87-A: SCHEMA_STORM_TURNS consecutive retry-burdened turns fail the run early, cheaper
        than limping to the budget wall. A FINISH is exempt (failing it would discard the
        authored summary), but still counts toward the streak.
        """
        ctx = self.ctx
        if ctx.schema_retries > retries_before:
            self._schema_storm_streak += 1
            if (self._schema_storm_streak >= SCHEMA_STORM_TURNS
                    and action["kind"] != "finish"):
                return verdicts.storm_verdict(ctx)
        else:
            self._schema_storm_streak = 0
        if streak >= REPEAT_FAIL:
            return (f"Stuck: the same action was repeated {streak} times in a row. "
                    "Aborting the run.")
        return None

    def _finish(self, action: dict) -> str | None:
        """The status when the finish stands, None when a guard set it aside for a turn — via
        engine/finish/finishstands.py, never the gate itself: a RAISING guard must not cost the
        summary.
        """
        # The reminder side fields ride a finish as `note` does; a `did`/`didnt` label is often
        # owed on exactly this turn.
        remind_note = remind.apply_ops(self, action, poll_s=POLL_S, replayable=True)
        # `turn:finish` fires here: a finish has no ordinary observation tail to ride.
        remind_note += remind.at_finish(self, action)
        # Actions written after the finish did not run either, if a guard sets it aside.
        remind_note += unexecuted_note(
            [unexecuted_row(a) for a in self.unexecuted],
            "a `finish` ends the run, so nothing written after it could run")
        outcome = finishstands.check_finish_or_stand(self, action, self.ctx)
        if outcome is None and remind_note and self.messages:
            self.messages[-1]["content"] += remind_note   # rides the guard's own message
        return outcome

    def _observe(self, action: dict, streak: int) -> None:
        """Run ONE action and append what came back, with its tails.

        The hold seam (engine/loop/hold.py) is asked first: a matching reminder or rule HOLDS the
        action before it runs, since after execution is after the consequence. Observation
        assists are asked BEFORE the observation is recorded, so the record names what fired —
        a resumed leg rebuilds its once-only guards from it (engine/loop/guardscope.py).
        """
        ctx = self.ctx
        obs = hold.before_dispatch(self, action) or actionroute.dispatch_checked(self, action, ctx)
        # Whether the rest of this reply still runs, and the actions that did NOT — stored on
        # this observation so a resumed leg replays the same words (engine/actions/replyactions.py).
        obs = {**obs, **chain.stop_fields(self, obs)}
        held = hold.after_dispatch(self, action, obs)   # held? and what entered (provenance)
        if donothing.grounds_a_finish(obs):
            donothing.record_grounding(self, action, obs)   # the count AND its kinds (D243)
            # F711: a DECLARED informational exit never counts (engine/observations/outcome.py)
            if key := failure_tally_key(ctx, action, obs):
                self.failures[key] = self.failures.get(key, 0) + 1
        fired = assist.at_observation(self, action, obs)
        tails = self._tails(action, obs, fired, held=held, streak=streak)
        ctx.transcript.event("observation", with_tails(assist.recorded(
            self, mediaops.without_bytes(obs), fired), tails), turn=ctx.turn)
        if obs.get("cancelled"):
            # A person stopped ONE call (F586). Recorded as its own event: in outcomes alone a
            # cancelled call is indistinguishable from one that failed fast.
            ctx.transcript.event("action_cancelled",
                                 {"kind": action["kind"],
                                  "brief": commandscreen.screened_capped(brief_value(action)),
                                  "exit": obs.get("exit")}, turn=ctx.turn)
        if self.admin_leg:
            # D62: the capability bypass is never silent — one audit line per action.
            from rsched.permissions.admin import log_admin_action
            log_admin_action(ctx.server.routines_home, run_id=ctx.run_id,
                             kind=action["kind"],
                             brief=commandscreen.screened_capped(brief_value(action)))
        text = live_observation(obs, ctx) + tails
        msg: dict = {"role": "user", "content": text}
        if obs.get("media"):  # view_image / auto-attach: the model sees it next turn
            msg["media"] = obs["media"]
        self.messages.append(msg)
        ctx.write_status()

    def _tails(self, action: dict, obs: dict, fired: list[Assist], *, held: bool,
               streak: int) -> str:
        """Everything that rides an observation — composed in `engine/prompt/tails.py`, which owns
        the ORDER the model reads them in (docs/prompt-anatomy.md §3b) and is where a new
        free layer is added, so this file stops growing by a line per layer.
        """
        return tails.compose(self, action, obs, fired, held=held, streak=streak, poll_s=POLL_S)


    # --- ending ------------------------------------------------------------------

    def _finish_run(self, status: str, summary: str, *, authored: bool = False,
                    reply_to: str | None = None, final: bool | None = None) -> str:
        """End the run — the one close-out every ending goes through (engine/finish/closeout.py)."""
        return closeout.finish_run(self, status, summary, authored=authored, reply_to=reply_to,
                                  final=final)
