"""Constructing an EngineLoop — the decisions made ONCE, before the first turn.

The load-bearing one is which kinds this run may emit: the workflow's `tools:` allowlist,
intersected with the routine's capabilities, plus the structural rules (a child holds nothing
gated; creation kinds reach top-level runs only). The action SCHEMA is projected from that set,
so a kind the run may not use is unrepresentable, not merely refused. Every per-loop layer then
builds its OWN state empty (`configure(loop)`); a resumed leg re-seeds the once-only ledgers
from the transcript (engine/loop/guardscope.py).
"""

from __future__ import annotations

import threading
from dataclasses import replace

from rsched.engine.actions import chain
from rsched.engine.actions.kindsurface import effective_kinds, schema_for_kinds
from rsched.engine.asks import grantoverlay
from rsched.engine.assists import assist
from rsched.engine.background import calls as background_calls
from rsched.engine.children.manager import ChildRuns
from rsched.engine.finish import finishstands, opentabs, reviseleg
from rsched.engine.memory import recall
from rsched.engine.observations import routines
from rsched.engine.prompt import schemaindex
from rsched.engine.reminders import layer as reminders
from rsched.engine.reminders import provenance
from rsched.messages import inbox, recipe_invitations
from rsched.permissions.admin import admin_marker, clear_admin_marker
from rsched.permissions.grantpolicy import load_policy
from rsched.runs import runkind
from rsched.runs.revise import REVISE_KINDS, clear_revise_marker, is_narrow, revise_marker

from . import archival, freightnote, hold, repetition, switches, turndebris
from .run_context import RunContext

#: The per-loop layers, in the order each builds its own state.
_LAYERS = (hold, reminders, assist, provenance, recall, archival, background_calls, repetition,
           opentabs, freightnote, turndebris)


def configure(loop, ctx: RunContext, workflow_body: str, instruction: str,
              abort_event: threading.Event | None = None,
              allowed_tools: list[str] | None = None, resume: bool = False) -> None:
    """Build everything an EngineLoop holds before its first turn."""
    loop.ctx = ctx
    # Resolve the finish path NOW, while the build on disk is the one this process booted
    # with — a run that ships a release would otherwise load a newer gate at its finish.
    finishstands.pin()
    _run_state(loop, ctx, workflow_body, instruction, abort_event, allowed_tools, resume)
    _permitted_kinds_and_grants(loop, ctx)
    loop.util_reminder = build_util_reminder(loop)
    switches.configure(loop)
    # The finish gate's two once-only budgets, built empty here and re-seeded by its `rebuild`.
    loop._challenged = set()
    loop._recipe_asked = False
    ctx.deliberation = ctx.routine.deliberation   # live level; control.json may re-set it
    _schema(loop, ctx)
    for layer in _LAYERS:
        layer.configure(loop)
    _window_state(loop, ctx)


def _run_state(loop, ctx: RunContext, workflow_body: str, instruction: str,
               abort_event: threading.Event | None, allowed_tools: list[str] | None,
               resume: bool) -> None:
    """What the run was given, and the turn state it starts with."""
    loop.workflow_body = workflow_body
    loop.instruction = instruction
    loop.resume = resume     # rehydrate the prior transcript instead of a clean start
    # The workflow's `tools:` allowlist (None = every kind); `finish` is always permitted.
    # `is not None`, NOT a falsy test: `tools: []` is a restriction, and must never fail open
    # into "unrestricted".
    loop.allowed_tools = (set(allowed_tools) | {"finish"}
                          if allowed_tools is not None else None)
    loop.abort_event = abort_event or threading.Event()
    # The same check, where the jailed runner can ask it: a util, script or shell command in
    # flight ends with this run (RunContext.aborted, process.run_jailed).
    ctx.aborted = loop._aborted
    loop.children = ChildRuns(loop)
    loop.messages = []
    loop.turn_records = []
    loop.failures = {}       # failure key → how often that call failed this run
    loop.consumed_dir = ctx.root_run_dir / "consumed"
    loop.final_summary = ""
    loop.dialog_qids = {}    # records an ask-back left open, by (type, subject) — dialog.py
    loop.executed_actions = 0  # actions that produced an observation this run
    loop.executed_kinds = set()   # …and their KINDS: what the claim guard may call taken
    chain.configure(loop)      # this reply's action queue and what it has read
    loop._schema_storm_streak = 0   # consecutive retry-burdened turns
    # This leg's wake, set in boot. After an authored finish (`leg_after_authored`) a resuming
    # message that only EXECUTES commands keeps the turn with the user; prose hands it to the
    # model. A run with its own work (a scheduled fire, crash recovery) always proceeds.
    loop.leg_commands = False
    loop.leg_prose = False
    loop.leg_after_authored = False


def _permitted_kinds_and_grants(loop, ctx: RunContext) -> None:
    """Settle `allowed_tools` for this leg, then the grant policy built over it.

    Gated capabilities come from the routine's CAPABILITIES mapping — user-set config a run
    cannot grant itself. Own-recipe writes are their own capability (`write_recipe`), never a
    side effect of a write root covering the routine dir; routine.yaml stays sealed either way.
    """
    unlocked = "write_recipe" in ((ctx.routine.capabilities or {}).get("actions") or [])
    # A "revise recipe" leg gets recipe write + the file-edit kinds for THIS leg only.
    revising, narrow = _revise_unlock(loop, ctx)
    # An ADMIN conversation leg (one-shot marker the web layer dropped) lifts CAPABILITY gating
    # for this leg only; structural gates still apply. Root conversations only.
    loop.admin_leg = admin_marker(ctx.run_dir) and runkind.is_root_conversation(ctx)
    clear_admin_marker(ctx.run_dir)
    # The kinds that can QUEUE reach every depth-0 run; the HANDLER decides between
    # materializing (root conversation) and queuing a proposal. Never a child: its proposal
    # traces to nothing.
    if loop.allowed_tools is not None and ctx.depth == 0:
        loop.allowed_tools |= set(routines.QUEUEABLE_KINDS)
    # LAST of the kind decisions: a narrow revise leg holds the recipe edit kinds and nothing
    # the widenings above added (engine/finish/reviseleg.py).
    reviseleg.configure(loop, narrow=narrow)
    loop._recipe_unlocked = unlocked or revising
    build_base_policy(loop, ctx.routine.grants)
    grantoverlay.restore(ctx)   # a resumed leg holds what this run was already granted
    loop.grants = ctx.grants = loop.base_grants.with_overlay(ctx.granted_now, ctx.denied_now)


def _take_invited_revisions(ctx: RunContext) -> bool:
    """Consume the revisions another routine proposed for THIS one and file them as this leg's
    instruction — True when there were any, which is what unlocks the recipe for the leg.

    Ordinary routine runs only (not a child, conversation or detached run). Best-effort: a
    broken spool leaves the invitation for the next fire rather than failing the boot.
    """
    if ctx.depth > 0 or runkind.is_conversation(ctx) or runkind.is_detached_run(ctx):
        return False
    try:
        records = recipe_invitations.take(ctx.server.routines_home, ctx.routine.slug)
        if not records:
            return False
        # `web-converse` is a LIVE via, so this leg's own boot drains it.
        inbox.file_message(ctx.routine.dir, recipe_invitations.instruction(records),
                           via="web-converse")
    except OSError:
        return False
    return True


def _revise_unlock(loop, ctx: RunContext) -> tuple[bool, bool]:
    """`(revising, narrow)` for this leg — whether its recipe is unlocked, and whether the leg
    is a NARROW one (an approved recipe-revision card, engine/finish/reviseleg.py).

    The /revise marker is read once and cleared here; an unlocked leg gains the file-edit kinds
    even where `tools:` omits them. An invited revision from another routine
    (messages/recipe_invitations.py) is the same one-leg unlock, consumed at init so a run is
    never rewritten mid-flight. It is taken before a full-leg marker (so it is not skipped
    unread), but not on a narrow leg, which makes only the edit its card approved.
    """
    marker = revise_marker(ctx.run_dir)
    narrow = loop.resume and is_narrow(marker)
    revising = narrow or _take_invited_revisions(ctx) or marker is not None
    if revising:
        clear_revise_marker(ctx.run_dir)
        if loop.allowed_tools is not None:
            loop.allowed_tools |= set(REVISE_KINDS)
    return revising, narrow


def build_base_policy(loop, grants_map: dict) -> None:
    """Set `loop.base_grants` — the run's CONFIG-derived grant policy, before the one-time
    overlay `grantoverlay.rebuild_policy` folds over it.

    ONE builder, shared with the live `grants` PATCH (`switches._adopt`): a second copy of
    these arguments drifts, silently dropping the recipe unlock, `admin` or a child's scope.
    """
    loop.base_grants = load_policy(loop.ctx.server.permissions_home,
                                   loop.ctx.routine.permissions,
                                   loop.ctx.routine.capabilities,
                                   current_run_ts=loop.ctx.run_ts,
                                   recipe_unlocked=bool(loop._recipe_unlocked),
                                   admin=loop.admin_leg,
                                   grants_map=grants_map)
    if loop.ctx.depth == 0 and runkind.is_root_conversation(loop.ctx):
        # `detach` is STRUCTURAL: a job that outlives the reply can only be delivered back
        # into a conversation, so a root conversation holds it and nothing else does.
        loop.base_grants = replace(loop.base_grants,
                                   actions=loop.base_grants.actions | {"detach"})
    if loop.ctx.depth > 0:
        # A child: capabilities are off by design, so a denial must name the child scope; and
        # its brief, not the archive, is its context (run_history "none").
        loop.base_grants = replace(loop.base_grants, is_child=True, run_history="none")


def build_util_reminder(loop) -> str:
    """The ONE-SHOT pointer to the util catalog, appended to the first user message only (the
    kickoff, or a resume's engine note).

    The catalog sits in CAPABILITIES and a failed util call carries its own repair hint, so a
    per-turn copy would be rent without information.
    """
    if loop.allowed_tools is not None and "util" not in loop.allowed_tools:
        return ""
    if loop.grants.allows_kind("write_util"):
        create = ("write_util to create/revise one"
                  + (" (needs the user's approval first)"
                     if loop.grants.needs_confirm(creating=True) else ""))
    else:
        create = ("note the gap with a deferred ask_user — the write_util capability "
                  "is switched off for this routine")
    return ("\n[tools: the CAPABILITIES catalog lists the global utils; run `util "
            f"name=list args=[\"<name>\"]` for one util's exact usage; "
            f"if none fits, {create}.]")


def _schema(loop, ctx: RunContext) -> None:
    """The transport's schema, projected onto the kinds this run may emit (as the prompt shows
    them); a mid-run grant re-projects it (`grantoverlay.apply_decision`).
    """
    # The repeat-streak escape hatch: identical valid actions in a row signal grammar
    # distortion, so at the warned streak the next completion runs schema-free. After two
    # rescues the provider schema stays OFF for the rest of the run.
    loop._shed_schema_turns = 0
    loop._sheds = 0
    loop._schema_off = False
    loop.action_schema = schema_for_kinds(effective_kinds(loop.allowed_tools, ctx.grants),
                                          reminders=bool(ctx.grants and ctx.grants.reminders_on))
    # When the prompt carries only the field index, a turn served with no grammar is handed
    # the full contract as an ENGINE NOTE (`serving._contract_if_unenforced`).
    loop._schema_is_index = schemaindex.wire_enforces(ctx)
    loop._contract_cut_at = 0   # the window that note was last cut to fit (`prompt/window.py`)


def _window_state(loop, ctx: RunContext) -> None:
    """The context window's bookkeeping, the history pointer and the finish reserve."""
    # After archiving, the history-index reminder rides right after each compaction, then
    # every tenth turn — not every turn, which would be pure rent on the context.
    loop._history_active = False
    loop._hist_note_countdown = 0
    # The RESERVED FINISH turn (finishreserve.py): which budget spent it, {resource, limit,
    # message}.
    loop._finish_reserved = False
    loop._budget_spent = None
    loop._last_compact_after = 0   # post-compaction size; gates re-compaction (anti-thrash)
    loop._evict_warned = False   # the one-turn warning before the middle is elided
    loop._evict_owed = None      # (cap, stage, economics) of the pass that warning deferred
    loop._stage_mark = None      # where the run stood last turn — the stage-boundary edge
    # Provider-calibrated token ratio; 1.0 until a completion reports (window.note_prompt_size).
    loop._token_ratio = 1.0
    try:
        hist_rel = str((ctx.run_dir / "history").relative_to(ctx.routine.dir))
    except ValueError:
        hist_rel = "history"
    loop._hist_rel = hist_rel
    loop._history_note = (
        f"\n[history: earlier turns are archived under {hist_rel}/INDEX.md — "
        "read_file the index and the relevant files before relying on memory.]")
