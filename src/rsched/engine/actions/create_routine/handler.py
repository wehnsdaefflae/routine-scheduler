"""The `create_routine` action handler — a conversation graduates the work it clarified with
the user into a scheduled routine, in TWO steps. The first call stores a DRAFT and returns a
preview; a later call with the SAME fields builds it, once the user approved that draft by its
confirm token. A changed field is a design change: it replaces the draft and restarts the
round-trip.

It builds only in a ROOT CONVERSATION. A scheduled run QUEUES the design as a proposal, a child
run is refused, and `revises` proposes a revision of an existing recipe instead (`revise`).
"""

from __future__ import annotations

from rsched.authoring import describe, outcome_contract
from rsched.authoring import draft as pattern_drafting
from rsched.authoring.scaffold import scaffold
from rsched.config import ServerConfig
from rsched.config.outcome import OutcomeConfig
from rsched.core.paths import read_yaml
from rsched.engine.loop.run_context import RunContext, work_dir
from rsched.messages.pending import queued_routine_obs
from rsched.runs.runkind import is_root_conversation
from rsched.settings import drafts as settings_drafts

from . import carrynotes, confirm, draft, draftlint, preview, revise
from .draft import Design

#: Below this many tokens left in the reply's budget, drafting the picked pattern (about two
#: full-context system-model calls, plus its lint repair) is refused rather than started — a
#: draft that tips the reply over its budget leaves neither the pattern nor the routine.
GEN_FLOOR_TOKENS = 20_000


def handle_create_routine(ctx: RunContext, action: dict) -> dict:
    """Store or refresh the draft (first step) or build it (confirmed second step) in a root
    conversation; QUEUE the design for the operator anywhere else. Returns the observation.

    `produces` is required before anything is created or queued.
    """
    if action.get("revises"):
        return revise.revise(ctx, action)
    design = Design.from_action(action)
    if (ctx.server.routines_home / design.slug).exists():
        return {"kind": "create_routine", "slug": design.slug, "already_exists": True}

    # the pattern is checked against the LIVE library at draft time, not after confirmation
    catalog = preview.workflow_catalog(ctx.server)
    if design.workflow not in {w["slug"] for w in catalog}:
        return preview.unknown_workflow(design.slug, design.workflow, catalog)

    declared = outcome_contract.parse(design.produces)
    # malformed: refused anywhere; absent: refused before a proposal is queued (and at confirm)
    if isinstance(declared, str) and (
            design.produces or not (ctx.depth or is_root_conversation(ctx))):
        return outcome_contract.refusal(design.slug, declared)
    if (elsewhere := _outside_a_conversation(ctx, design)) is not None:
        return elsewhere
    if (pending := _round_trip(ctx, design, action.get("confirm"), catalog)) is not None:
        return pending
    if isinstance(declared, str):       # the contract is the one field a confirm may not lack
        return outcome_contract.refusal(design.slug, declared)
    return _materialize(ctx, design, declared)


def _outside_a_conversation(ctx: RunContext, design: Design) -> dict | None:
    """What happens when the caller is not a root conversation — None when it IS one.

    A CHILD run is refused (it must not create routines as a side effect); a
    top-level SCHEDULED run queues a proposal — it has a user, just not right now, and one click
    on the Decisions page builds the queued design through the same scaffold.
    """
    if ctx.depth > 0:
        return {"kind": "create_routine", "rejected": True,
                "reason": "create_routine is not available inside a child run — a child "
                          "must not create routines as a side effect. Hand the design back in "
                          "your finish summary and let the run that started you decide."}
    if not is_root_conversation(ctx):
        # judged against the live vocabulary by the queue, so a bad proposal is refused to
        # THIS run
        return queued_routine_obs(ctx, design.fields())
    return None


def _round_trip(ctx: RunContext, design: Design, presented: object,
                catalog: list[dict]) -> dict | None:
    """The preview→approval round-trip: the observation to return, or None when this call is
    CONFIRMED and may build.

    A call is not a confirmation when it is a first draft or a design change (both write the
    draft, which mints a new token), when the drafting reply itself repeats it with nothing
    said by the user since, or when the approval it presents is not the user's own.
    """
    patterns = preview.settings_patterns(ctx.server, design.workflow)
    mem_dir = work_dir(ctx) / draftlint.MEM_DIRNAME
    stored = draft.load(ctx)
    if stored is None or not draft.holds(stored, design):
        return preview.observation(draft.store(ctx, design), catalog, patterns,
                                   updated=stored is not None, mem_dir=mem_dir)
    if draft.unanswered(ctx, stored):
        return preview.observation(stored, catalog, patterns, updated=False, same_reply=True,
                                   mem_dir=mem_dir)
    if held := confirm.problem(ctx, stored, presented):
        return preview.withheld(stored, held)
    return None


def _generate_pattern(ctx: RunContext, design: Design) -> str | dict:
    """Draft the fitted pattern the user picked. Returns its library slug, or an observation
    dict when it could not be drafted.

    Never falls back to a catalog pattern on failure: the user chose `generate` over all of them.
    """
    def refused(reason: str) -> dict:
        return {"kind": "create_routine", "slug": design.slug,
                "workflow": preview.GENERATE_SLUG, "rejected": True, "reason": reason}

    remaining = ctx.tokens_remaining()
    if remaining is not None and remaining < GEN_FLOOR_TOKENS:
        return refused("not enough token budget left to draft a new pattern and lint-repair "
                       "it. Nothing was created. Tell the user, and either pick a catalog "
                       "pattern with them or let a later reply do the drafting.")
    try:
        return pattern_drafting.draft_workflow(ctx.server, design.instruction,
                                               hint=design.name, on_usage=ctx.add_usage)
    except Exception as exc:
        return refused(f"drafting a new pattern failed ({exc}). Nothing was created. Say so "
                       "and settle the workflow question with the user again — do NOT "
                       "silently build on a catalog pattern they did not choose.")


def _materialize(ctx: RunContext, design: Design, outcome: OutcomeConfig) -> dict:
    """The confirmed half: draft the fitted pattern if that is what the user picked, then build
    the routine through `authoring.scaffold`, the one materializer. Every failure here is an
    OBSERVATION the model can act on — a conversation must never die because a build step did.
    """
    slug, workflow = design.slug, design.workflow
    if workflow == preview.GENERATE_SLUG:
        drafted = _generate_pattern(ctx, design)
        if isinstance(drafted, dict):
            return drafted          # refused or failed — the draft stands, nothing created
        workflow = drafted
    try:
        # A generated description; falls back to the name when no endpoint answers.
        description = describe.generate_description(
            ctx.server, name=design.name, instruction=design.instruction,
            workflow_slug=workflow)
        routine_dir = scaffold(ctx.server, slug=slug, name=design.name,
                               instruction=design.instruction, workflow_slug=workflow,
                               description=description, pattern=design.pattern,
                               setup=design.setup, done_when=design.done_when,
                               finish_line=design.finish_line, never=design.never,
                               outcome=outcome)
    except ValueError as exc:
        # bad slug, unknown workflow, or a dir that appeared mid-flight — a teaching rejection,
        # corrected by the model, never a crash
        return {"kind": "create_routine", "slug": slug, "error": str(exc)}
    except OSError as exc:
        # the filesystem shifted under the build (e.g. the half-made dir was deleted)
        return {"kind": "create_routine", "slug": slug,
                "error": f"materialization failed mid-build ({exc}); nothing usable was "
                         "created — check the routines home and try again"}
    carried = carrynotes.carry(work_dir(ctx) / carrynotes.MEM_DIRNAME, routine_dir,
                               design.carry_notes)
    draft.discard(ctx)
    proposed = settings_drafts.read(ctx.server.routines_home, slug)
    return {"kind": "create_routine", "slug": slug, "name": design.name,
            "workflow": workflow, "created": True, "dir": str(routine_dir),
            **carrynotes.observation_keys(carried),
            "pattern": str(read_yaml(routine_dir / "routine.yaml", {}).get("pattern") or ""),
            "proposed": sorted((proposed or {}).get("changes") or {}),
            "url": _routine_page_url(ctx.server, slug),
            "rescan_s": ctx.server.registry_rescan_s}


def _routine_page_url(server: ServerConfig, slug: str) -> str:
    """Where the user can open the routine: absolute when `public_url` is set, else the in-app
    route.
    """
    base = str(server.public_url or "").rstrip("/")
    return f"{base}/#/routine/{slug}" if base else f"#/routine/{slug}"
