"""The engine turn loop — the workflow-as-harness core.

`EngineLoop.run` is the ONE place the turn cycle's order is written: abort → budget check (the
reserved finish turn) → the turn boundary → one completion (schema-validated, with retries) →
the turn lands → the fail-fast verdicts → every action of the reply, in order (the finish gate,
or dispatch → observation). Each step's body lives beside what it serves: construction in
`construct.py`, the first message list in `boot.py`, the between-turn feeds in `feeds.py` and
`switches.py`, how a run ends in `engine/finish/closeout.py`.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rsched.endpoints.base import EndpointError
from rsched.engine.actions import chain, eventmarks, perform, route, sidefields
from rsched.engine.actions.canon import brief_value
from rsched.engine.actions.replyactions import unexecuted_note, unexecuted_row
from rsched.engine.assists import assist
from rsched.engine.assists.state import AssistState
from rsched.engine.context.compaction import turn_record
from rsched.engine.files import mediaops
from rsched.engine.finish import closeout, donothing, finishstands, verdicts
from rsched.engine.finish.verdicts import SCHEMA_STORM_TURNS
from rsched.engine.models.completion import MAX_SCHEMA_ATTEMPTS, next_action
from rsched.engine.observations.outcome import failure_tally_key, stamp_informational
from rsched.engine.observations.render import live_observation, with_tails
from rsched.engine.oversight.ladder import at_boundary as _ladder_at_boundary
from rsched.engine.prompt import tails
from rsched.engine.reminders import layer as reminders
from rsched.engine.reminders import ops as reminder_ops
from rsched.library.assists import Assist
from rsched.permissions.admin import log_admin_action
from rsched.redaction import commandscreen

from . import archival, construct, finishreserve, hold, repetition
from .boot import boot
from .control import POLL_S, RunAborted, abort_requested, pause_gate
from .feeds import announce_finished_children, announce_started_children, drain_injections
from .repetition import REPEAT_FAIL
from .run_context import RunContext
from .switches import (
    apply_config_change,
    apply_deliberation_switch,
    apply_model_switch,
    apply_rule_additions,
    apply_rule_drop,
)

if TYPE_CHECKING:
    from rsched.engine.background.calls import BackgroundCalls
    from rsched.engine.children.manager import ChildRuns
    from rsched.engine.reminders.layer import ReminderState
    from rsched.permissions.grantpolicy import GrantPolicy


class EngineLoop:
    """One run's turn loop: each turn, ONE valid JSON reply → its actions dispatched in order →
    their observations, until `finish`. `resume=True` rehydrates a prior transcript and
    continues it.

    The attributes below are what `construct.configure` builds — declared so the class says
    what an EngineLoop HOLDS. Each per-loop layer owns its own group and builds it in its
    `configure(loop)`; a layer outside this package may add state of its own on first use.
    """

    # --- what the run was given ---
    ctx: RunContext
    workflow_body: str
    instruction: str
    resume: bool
    abort_event: threading.Event
    # --- what it may emit (construct.py; a mid-run grant re-projects the schema) ---
    allowed_tools: set[str] | None
    admin_leg: bool
    _recipe_unlocked: bool
    base_grants: GrantPolicy
    grants: GrantPolicy
    action_schema: dict
    _schema_is_index: bool
    # --- the conversation and the turn state ---
    messages: list[dict]
    turn_records: list[dict]
    children: ChildRuns
    consumed_dir: Path
    final_summary: str
    util_reminder: str
    executed_actions: int
    executed_kinds: set[str]
    failures: dict[str, int]
    dialog_qids: dict[tuple[str, str], str]
    leg_commands: bool
    leg_prose: bool
    leg_after_authored: bool
    _schema_storm_streak: int
    _shed_schema_turns: int
    _sheds: int
    _schema_off: bool
    _finish_reserved: bool
    _budget_spent: dict | None
    # --- this reply's actions (engine/actions/chain.py) ---
    unexecuted: list[dict]
    chain_queue: list[dict]
    chain_run: int
    chain_seen: set[str]
    chain_opening: set[str] | None
    # --- the context window and the archived history (engine/prompt/window.py, archival.py) ---
    _archival: archival.Pending | None
    _history_active: bool
    _hist_note_countdown: int
    _hist_rel: str
    _history_note: str
    _last_compact_after: int
    _evict_warned: bool
    _evict_owed: tuple | None
    _stage_mark: Any
    _token_ratio: float
    # --- this package's layers ---
    holds: set[tuple[str, str]]
    shape: repetition.Shape
    applied_signals: dict[str, str]
    freight_named: set[str]
    _turn_debris: list[dict]
    # --- the layers of other engine packages, each built by its own `configure` ---
    _challenged: set[str]
    _recipe_asked: bool
    _tabs_asked: bool
    revise_leg: bool
    revise_prior_status: str
    reminders: ReminderState
    assists: AssistState
    ingested: dict | None
    _recalled: set[str]
    _recall_after: int
    _memrecalled: set[str]
    _memrecall_after: int
    background: BackgroundCalls

    def __init__(self, ctx: RunContext, workflow_body: str, instruction: str,
                 abort_event: threading.Event | None = None,
                 allowed_tools: list[str] | None = None, resume: bool = False):
        construct.configure(self, ctx, workflow_body, instruction, abort_event,
                            allowed_tools, resume)

    def _aborted(self) -> bool:
        return abort_requested() or self.abort_event.is_set()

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
                    finishreserve.reserve(self, spent)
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
                streak = repetition.identical_streak(self, action)
                if verdict := self._fail_fast(action, retries_before, streak):
                    return self._finish_run("failed", verdict)
                # Every action this ONE reply wrote, in order, inside this turn.
                if (outcome := chain.take_turn(self, action, streak)) is not None:
                    return outcome
        except RunAborted:
            return closeout.aborted(self)   # names the ACTOR that stopped it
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
        # The escalation ladder (opt-in) runs before the inbox drain, so a due rung's directive
        # is drained below as ordinary freight.
        _ladder_at_boundary(self)
        apply_model_switch(self)
        apply_deliberation_switch(self)
        apply_rule_additions(self)
        apply_rule_drop(self)
        apply_config_change(self)
        drain_injections(self)
        announce_finished_children(self)
        announce_started_children(self)   # the `spawn` assist point: once per child
        assist.at_boundary(self)     # rule assists whose moment arrived, as ENGINE NOTEs
        perform.perform_due(self)    # …and the actions those rules have the engine run
        archival.collect(self)       # a background archival landed since the last turn
        self.background.collect()    # backgrounded actions whose observation has landed

    def _land(self, action: dict, usage: dict | None = None, *, chained: bool = False) -> None:
        """The accepted action becomes the turn: counted, recorded with its phase (and an alias
        spelling, kindaliases), its note filed, appended as the model's message, remembered.

        Inside the SAME turn, the counter not advancing: a CHAINED element (its event names it,
        spend on the reply's first), and the retry a USAGE REFUSAL paid for (chain.py).
        """
        ctx = self.ctx
        if not chained and not chain.spend_retry_credit(self):
            ctx.turn += 1
        # The RECORD is screened for credentials, the action itself is not.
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

        SCHEMA_STORM_TURNS consecutive retry-burdened turns fail the run early, cheaper than
        limping to the budget wall; a FINISH is exempt (failing it would discard the authored
        summary) but still counts toward the streak. REPEAT_FAIL identical actions in a row
        end it too.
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
        remind_note = reminder_ops.apply_ops(self, action, poll_s=POLL_S, replayable=True)
        # `turn:finish` fires here: a finish has no ordinary observation tail to ride.
        remind_note += reminders.at_finish(self, action)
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

        The hold seam (hold.py) is asked first: a matching reminder or rule HOLDS the action
        before it runs, since after execution is after the consequence. Observation assists are
        asked BEFORE the observation is recorded, so the record names what fired — a resumed leg
        rebuilds its once-only guards from it (guardscope.py).
        """
        ctx = self.ctx
        obs = hold.before_dispatch(self, action) or route.dispatch_checked(self, action, ctx)
        # Whether the rest of this reply still runs, and the actions that did NOT — stored on
        # this observation so a resumed leg replays the same words.
        obs = {**obs, **chain.stop_fields(self, obs)}
        # A non-zero exit the callee DECLARED informational is marked as such, here, where the
        # docstring is still readable: every later reader works from the kept transcript alone.
        obs = {**obs, **stamp_informational(ctx, action, obs)}
        held = hold.after_dispatch(self, action, obs)   # held? and what entered (provenance)
        if donothing.grounds_a_finish(obs):
            donothing.record_grounding(self, action, obs)   # the count AND its kinds
            # a DECLARED informational exit never counts (engine/observations/outcome.py)
            if key := failure_tally_key(ctx, action, obs):
                self.failures[key] = self.failures.get(key, 0) + 1
        fired = assist.at_observation(self, action, obs)
        tail = self._tails(action, obs, fired, held=held, streak=streak)
        ctx.transcript.event("observation", with_tails(assist.recorded(
            self, mediaops.without_bytes(obs), fired), tail), turn=ctx.turn)
        if obs.get("cancelled"):
            # A person stopped ONE call. Recorded as its own event: in outcomes alone a
            # cancelled call is indistinguishable from one that failed fast.
            ctx.transcript.event("action_cancelled",
                                 {"kind": action["kind"],
                                  "brief": commandscreen.screened_capped(brief_value(action)),
                                  "exit": obs.get("exit")}, turn=ctx.turn)
        if self.admin_leg:
            # the capability bypass is never silent — one audit line per action
            log_admin_action(ctx.server.routines_home, run_id=ctx.run_id,
                             kind=action["kind"],
                             brief=commandscreen.screened_capped(brief_value(action)))
        text = live_observation(obs, ctx) + tail
        msg: dict = {"role": "user", "content": text}
        if obs.get("media"):  # view_image / auto-attach: the model sees it next turn
            msg["media"] = obs["media"]
        self.messages.append(msg)
        ctx.write_status()

    def _tails(self, action: dict, obs: dict, fired: list[Assist], *, held: bool,
               streak: int) -> str:
        """Everything that rides an observation — composed in `engine/prompt/tails.py`, which
        owns the ORDER the model reads them in and is where a new layer is added.
        """
        return tails.compose(self, action, obs, fired, held=held, streak=streak, poll_s=POLL_S)

    # --- ending ------------------------------------------------------------------

    def _finish_run(self, status: str, summary: str, *, authored: bool = False,
                    reply_to: str | None = None, final: bool | None = None) -> str:
        """End the run — the one close-out every ending goes through (engine/finish/closeout.py)."""
        return closeout.finish_run(self, status, summary, authored=authored, reply_to=reply_to,
                                  final=final)
