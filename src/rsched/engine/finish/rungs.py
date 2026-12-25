"""The finish ladder's RUNGS — each guard's question, who it may be asked of, and their order.

`RUNGS` is the ladder `gate.check_finish` walks. A rung's question reads the `Finish` and returns
a `Deferral` (its own teaching message, and the keys its observation records) or None; its
access policy is declared beside it, so a new rung cannot drop half of it by copying a neighbour.
Every import is at module scope and must stay there: a lazy import resolves fresh from disk, so
a run that edits `src/rsched/` would meet a newer module mid-finish.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, Any

from rsched.engine.assists import assist, points
from rsched.engine.goals import goals
from rsched.engine.jobs import ledger as job_ledger
from rsched.engine.loop.feeds import drain_injections
from rsched.library import donewhen
from rsched.messages import channels, inbox
from rsched.runs import finishline, runkind

from . import accounting, exitchecks, opentabs, recipeproposal, verifier
from .actionclaims import unbacked_action_claims

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext

#: The hook point the ladder fires at, and the name it carries in `points.Mechanism`.
POINT = "pre-finalize"
MECHANISM = "guard"

#: What a rung delivers, in `points.Payload`'s vocabulary: the finish is set aside and the model
#: reads PROSE — a reminder delivered by holding, never a `hold` that prevents an action.
PAYLOAD = "remind"

#: `(done-when lines and open goals, open finish-line outcomes)` a finish answers for.
Owed = tuple[list[dict], list[dict]]

#: A rung's objection: the message the run reads, and the keys its observation records — the
#: first of which names the rung to the console and to `measures/frictions.py`.
Deferral = tuple[str, dict[str, Any]]


@dataclass
class Finish:
    """One authored finish on its way up the ladder: what it carries, and what the rungs have
    established about it so far. `verdicts` is mutated by a binding exit check on purpose.
    """

    loop: Any
    ctx: RunContext
    action: dict[str, Any]
    #: `{line id: the objection}` for each `met` the run re-asserted over the judge.
    disputes: dict[str, str] = field(default_factory=dict)

    @cached_property
    def conversation(self) -> bool:
        return self.ctx.depth == 0 and runkind.is_conversation(self.ctx)

    @cached_property
    def owed(self) -> Owed | None:
        return _owed(self.loop, self.ctx, self.action)

    @cached_property
    def verdicts(self) -> dict[str, tuple[str, str]]:
        return accounting.parse(self.action.get("accounting"))

    @property
    def summary(self) -> str:
        return str(self.action.get("summary") or "")


def _owed(loop: Any, ctx: RunContext, action: dict) -> Owed | None:
    """What this finish must account for, or None when it owes nothing: a child, a follow-up
    after a routine run already ended, a conversation reply that is not final.

    A routine run whose goals began with the operator's brief owes them in place of its
    Done-when list. A conversation owes only its goals, and only on a reply it declares `final`
    — its other replies hand back before the job is done, by design.
    """
    lines: list[dict] = []
    outcomes: list[dict] = []
    if ctx.depth > 0:
        pass
    elif runkind.is_conversation(ctx):
        lines = goals.owed(ctx.goals) if action.get("final") is True else []
    elif not getattr(loop, "leg_after_authored", False):
        briefed = any(g.get("source") == "brief" for g in ctx.goals)
        lines = [*([] if briefed else donewhen.read(ctx.routine.dir)), *goals.owed(ctx.goals)]
        outcomes = finishline.open_outcomes(finishline.load(ctx.routine.dir))
    return (lines, outcomes) if lines or outcomes else None


def _met_claims(verdicts: dict, done: list[dict], outcomes: list[dict]) -> list[dict]:
    """The lines the accounting marks `met`, with what each says — what the claim checks read.
    An outcome's `met` counts only where the run is its judge.
    """
    lines = [*done, *(o for o in outcomes if o["judge"] == "run")]
    return [{"id": x["id"], "text": x["text"], "stage": x.get("stage", "")}
            for x in lines if verdicts.get(x["id"], ("",))[0] == "met"]


# ---- the rungs' questions, in ladder order ---------------------------------------------------

def _pending_user_input(finish: Finish) -> Deferral | None:
    """A user message landed between this turn's inbox drain and the finish: it is delivered,
    never silently outlived.
    """
    if not inbox.has_pending_messages(finish.ctx.routine.dir, vias=channels.LIVE_MESSAGE_VIAS):
        return None
    message = ("OBSERVATION (finish deferred): a user message arrived while you were "
               "finishing — it is delivered below instead of being dropped. Address it, then "
               "finish again with an updated summary.")
    return message, {"pending_user_input": True}


def _asked_back(finish: Finish) -> Deferral | None:
    """The operator replied to the approval this finish's `remind` op filed WITHOUT deciding
    (engine/asks/dialog.py): a finish that stood would leave his question unanswered.
    """
    if not finish.loop.reminders.asked_back:
        return None
    message = ("OBSERVATION (finish deferred): the user replied to the approval this finish "
               "asked for WITHOUT deciding — their words are in the reminder note below. "
               "Answer them, then finish again carrying the same `remind` op (or a revised "
               "one) — that re-submits the approval.")
    return message, {"asked_back": True}


def _final_undeclared(finish: Finish) -> Deferral | None:
    """A conversation reply leaves a goal open without saying whether it is FINAL — the one
    field that decides what the finish owes (the goal is met now, or waits for the next reply).
    """
    if not finish.conversation or isinstance(finish.action.get("final"), bool):
        return None
    still = [g["id"] for g in goals.open_goals(finish.ctx.goals)]
    if not still:
        return None
    message = (f"OBSERVATION (finish deferred): goals are open ({', '.join(still)}) — declare "
               "whether this reply is FINAL. `final: true` when it delivers what the person "
               "asked, with `accounting` carrying `b<n> met: <evidence>` for each open goal; "
               "`final: false` when you are handing back before that (progress, a question "
               "only they can answer, a blocker) and the goals stay open. Then finish again.")
    return message, {"final_undeclared": True}


def _jobs_owed(finish: Finish) -> Deferral | None:
    """Gated processing (engine/jobs/ledger.py): a task due this run has no checkpoint. Asked
    before the accounting, because the routine's own Done when is answered once its jobs are.
    """
    message = job_ledger.finish_owed(finish.loop)
    return None if message is None else (message, {"jobs_owed": True})


def _accounting(finish: Finish) -> Deferral | None:
    """The accounting FIELD does not answer every line the finish owes — checked for presence,
    shape and a content floor, never semantics.

    Presence is read from the raw field: one that never arrived parses like one full of
    unparseable entries, and absence gets its own message. A conversation reply reaching this
    rung declared itself `final`, which is the claim that every open goal is met.
    """
    if finish.owed is None:
        return None
    entries = finish.action.get("accounting")
    found = accounting.problems(finish.verdicts, *finish.owed, final=finish.conversation,
                                arrived=accounting.arrived(entries),
                                waits=accounting.waits(entries))
    return (accounting.deferral(found), {"accounting": found}) if any(found.values()) else None


def _recipe_verdict(finish: Finish) -> Deferral | None:
    """The summary never says whether this run's own recipe should change. Silence is the one
    answer the record cannot read: a recipe nobody judged and one judged fine look identical.

    Asked at most once per guard scope (`loop._recipe_asked`, rebuilt by `rebuild`). FILING a
    proposal is the close-out's, because a spent reserved finish turn never reaches this gate.
    """
    loop = finish.loop
    # `getattr` with a default: a loop missing the field must not cost the run its finish
    if (getattr(loop, "_recipe_asked", False)
            or not recipeproposal.asks_for_revisions(finish.ctx)
            or recipeproposal.answered_the_ask(finish.summary)):
        return None
    loop._recipe_asked = True
    return recipeproposal.deferral_message(), {"recipe_verdict": True}


def _open_tabs(finish: Finish) -> Deferral | None:
    """A tab this run opened in the shared browser and never closed (`opentabs`)."""
    return opentabs.unclosed(finish.loop, finish.ctx)


def _assist(finish: Finish) -> Deferral | None:
    """A general rule whose moment is the ending itself. `assist.at_finish` allows it at most
    once per guard scope, so a rule can ask but never negotiate; the deferral names the assists
    behind it, which keeps "once" across a resume.
    """
    deferral = assist.at_finish(finish.loop, finish.action)
    if not deferral:
        return None
    message, keys = deferral
    return message, {"assist": True, "assists": keys}


def _no_actions(finish: Finish) -> Deferral | None:
    """Fabrication guard: an ok-finish as the very first action has no observation behind any
    claim. Its deferral records no key, which is what `frictions` counts it by.
    """
    if finish.action["status"] != "ok" or finish.loop.executed_actions != 0:
        return None
    message = ("OBSERVATION (finish REJECTED): you have not executed a single action this "
               "run, so the workflow cannot be complete and none of your claims have "
               "observations behind them. Start at workflow step 1 and do the actual work.")
    return message, {}


def _unbacked_claims(finish: Finish) -> Deferral | None:
    """The summary claims a high-signal action the run never took (`actionclaims`). Meta
    routines are exempt: they quote other runs' actions.

    Asked on the RESERVED finish turn too, where a rejection would lose the summary: there the
    claim is recorded as an `error` event and the finish stands.
    """
    loop, ctx = finish.loop, finish.ctx
    if finish.action["status"] != "ok":
        return None
    unbacked = unbacked_action_claims(
        finish.action.get("summary", ""),
        loop.executed_kinds,     # what EXECUTED, never what was merely emitted
        is_meta="meta" in (ctx.routine.tags or []))
    if not unbacked:
        return None
    if loop._finish_reserved:
        ctx.transcript.event("error", {"where": "finish",
            "message": "reserved finish turn: summary claims "
                       f"{', '.join(unbacked)} with no such action this run — the "
                       "finish stands because rejecting it would lose the summary"})
        return None
    message = (f"OBSERVATION (finish REJECTED): your summary states you performed "
               f"{', '.join(unbacked)}, but no such action was taken this run. Either "
               "actually take the action now, or remove that claim from your summary, "
               "then finish again.")
    return message, {"unbacked_claims": unbacked}


def _challenge(finish: Finish, message: str, keys: dict[str, Any]) -> Deferral:
    """An objection to `met` lines, entered in the one-objection-per-line ledger both claim
    rungs share (`loop._challenged`, kept across a resume by `rebuild`).
    """
    lines = list(keys["claims_unsupported"])
    finish.loop._challenged.update(lines)
    finish.ctx.claims_challenged += len(lines)
    return message, keys


def _checks_failed(finish: Finish) -> Deferral | None:
    """A `met` line whose stage DECLARES an output that is not there (`exitchecks`): read off
    the filesystem and the run's file record, so it costs no model call and is asked first.

    A binding check that still fails after the run re-asserted `met` writes that line `unmet`
    into the verdicts — the one thing no judge objection does, because the check read the
    filesystem rather than a conversation tail.
    """
    if finish.owed is None:
        return None
    checked = exitchecks.failures(finish.ctx, _met_claims(finish.verdicts, *finish.owed))
    if fresh := [c for c in checked if c["id"] not in finish.loop._challenged]:
        return _challenge(finish, exitchecks.challenge_message(fresh),
                          {"claims_unsupported": [c["id"] for c in fresh],
                           "checks_failed": True})
    for c in checked:
        if c.get("binding"):
            finish.verdicts[c["id"]] = ("unmet", f"check failed: {c['evidence']}")
    return None


def _claims_unsupported(finish: Finish) -> Deferral | None:
    """A `met` line the run's own record does not support, by ONE prose judge (`verifier`).

    Fail-open, and at most one objection per line per guard scope: a re-asserted `met` stands
    and is recorded as disputed. A stage never entered rides the claim as a HINT only, since
    stage entry is an unreliable signal.
    """
    if finish.owed is None:
        return None
    ctx = finish.ctx
    claims = _met_claims(finish.verdicts, *finish.owed)
    cov = ctx.stage_coverage()
    if cov["declared"]:
        claims = verifier.hinted(claims, set(cov["entered"]))
    objections = verifier.refuted(finish.loop, claims, finish.summary)
    if fresh := [o for o in objections if o["id"] not in finish.loop._challenged]:
        return _challenge(finish, verifier.challenge_message(fresh),
                          {"claims_unsupported": [o["id"] for o in fresh],
                           "objections": fresh})
    finish.disputes = {o["id"]: o["evidence"] for o in objections}
    ctx.claims_disputed += len(finish.disputes)
    return None


def rebuild(loop: Any, events: list[dict]) -> None:
    """Re-seed the rungs' once-per-scope ledgers from the deferrals recorded inside the guard
    scope (engine/loop/guardscope.py), so a resumed leg does not re-argue a line already
    objected to (`claims_unsupported`, on a deferred finish or a goal check) or ask for the
    recipe verdict twice.
    """
    loop._challenged = set()
    loop._recipe_asked = False
    for ev in events:
        payload = ev.get("payload") or {}
        if ev.get("type") == "observation" and payload.get("kind") in ("finish", "goal"):
            loop._challenged.update(str(i) for i in payload.get("claims_unsupported") or [])
            loop._recipe_asked = loop._recipe_asked or bool(payload.get("recipe_verdict"))


# ---- the ladder ------------------------------------------------------------------------------

@dataclass(frozen=True)
class Rung:
    """One guard on the ladder: its question, and WHO it may be asked of.

    The access policy is declared per rung so a new rung cannot drop half of it by copying a
    neighbour: a child owes no accounting, and deferring the RESERVED finish turn would
    force-finish the run and lose the summary the reserve exists to author.
    """

    #: The key its deferral records (`no_actions` alone records none).
    key: str
    ask: Callable[[Finish], Deferral | None]
    top_level_only: bool = True
    skip_reserved: bool = True
    #: Asked on a narrow revise leg (`reviseleg`)? False for every rung about the run's TASK,
    #: which the proposing leg already answered.
    on_revise_leg: bool = True
    #: Run once the deferral has landed in the conversation.
    after: Callable[[Any], None] | None = None

    @property
    def payload(self) -> str:
        return PAYLOAD


#: THE LADDER, in the order `gate.check_finish` asks it.
RUNGS: tuple[Rung, ...] = (
    # the message it announces is drained in below the deferral
    Rung("pending_user_input", _pending_user_input, after=drain_injections),
    Rung("asked_back", _asked_back),
    Rung("final_undeclared", _final_undeclared),
    # Asked at any depth and on the reserved turn: a child can hold jobs, and one action (a
    # checkpoint) settles the rung, so it can never trap a run.
    Rung("jobs_owed", _jobs_owed, top_level_only=False, skip_reserved=False,
         on_revise_leg=False),
    Rung("accounting", _accounting, on_revise_leg=False),
    Rung("recipe_verdict", _recipe_verdict, on_revise_leg=False),
    # Top-level only: a child's session handle is written beside the parent's, whose own rung
    # covers it. Asked on a revise leg too — the tab is still open there.
    Rung("open_tabs", _open_tabs),
    Rung("assist", _assist, on_revise_leg=False),
    Rung("no_actions", _no_actions),
    Rung("unbacked_claims", _unbacked_claims, skip_reserved=False),
    # Two halves of one question, sharing each line's single challenge; the sensor has its own
    # key so the console and `frictions` can tell its objection from the judge's.
    Rung("checks_failed", _checks_failed, on_revise_leg=False),
    Rung("claims_unsupported", _claims_unsupported, on_revise_leg=False),
)

RUNG_BY_KEY: dict[str, Rung] = {r.key: r for r in RUNGS}

#: The keys, in ladder order — the order `frictions` reads a deferral's keys in.
RUNG_KEYS = tuple(r.key for r in RUNGS)


def _policy_ok(loop: Any, ctx: Any, rung: Rung) -> bool:
    """The rung's declared access policy, asked of THIS finish.

    `getattr` with explicit defaults: inside `points.firing` an exception means "did not fire",
    so a missing attribute would silently disable a guard.
    """
    if rung.top_level_only and getattr(ctx, "depth", 0) != 0:
        return False
    if not rung.on_revise_leg and getattr(loop, "revise_leg", False):
        return False
    return not (rung.skip_reserved and getattr(loop, "_finish_reserved", False))


def eligible(loop: Any, ctx: Any, key: str) -> bool:
    """May the rung named `key` be ASKED of this finish?

    Decided by the one hook-point evaluator, so the gate inherits its invariants: a payload the
    point cannot carry never fires, and a predicate that raises means "did not fire". False for
    an undeclared key, so a stale caller degrades to the finish standing.
    """
    rung = RUNG_BY_KEY.get(str(key or ""))
    if rung is None:
        return False
    return bool(points.firing(POINT, [rung], lambda r: _policy_ok(loop, ctx, r),
                              payload=lambda r: r.payload))
