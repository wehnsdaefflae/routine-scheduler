"""The routine READ surfaces: dashboard cards, the detail payload, the setup surface, the
recommendations, recipe health and its revert, and the phase graph.

The write half is `api_routine_edit` (rules, permissions, run-now, archive) and
`api_routine_patch` (the one validated config writer); a routine's artifacts and recipe FILES
are `api_routine_files`.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from rsched.config import ROUTINE_MODEL_ROLES, rolechecks, schedule, timezone
from rsched.config.base import DEFAULT_LADDER, DEFAULT_TURN_INTERVAL
from rsched.engine.oversight.ladder import oversight_turns_for
from rsched.fleet import lanes
from rsched.machines import privilege
from rsched.readmodels.run_view.rows import run_row
from rsched.readmodels.stats.stats import monthly_spend
from rsched.runs.gate_history import verdict as gate_verdict
from rsched.scheduling import triggers as triggers_mod
from rsched.settings.config_fields import decision_picker, effort_picker

from .api_jobs import layer_on

# The detail payload is the CARD plus this routine's own depth, so the two surfaces cannot
# disagree about what a card says — one definition, in the module that owns the grid.
from .api_routine_cards import _card
from .routines_common import (
    _info,
    _state,
    permission_layers_detail,
    queue_or_apply,
)

router = APIRouter(tags=["routines"])

@router.get("/routines/{slug}/surface")
def routine_setup_surface(request: Request, slug: str) -> dict:
    """What this routine still needs — the forward reading of the dependency graph.

    Derived live on every call, never stored: the library moves under a routine (a run may
    revise the utils and rules it is made of), so a persisted answer would be stale the first
    time somebody ran write_util.
    """
    from rsched.setup.surface import routine_surface

    return routine_surface(_state(request).server, _info(request, slug).cfg)


@router.get("/routines/{slug}")
def routine_detail(request: Request, slug: str) -> dict:
    info = _info(request, slug)
    server = _state(request).server
    d = info.cfg.dir
    ledger = d / "LEDGER.md"
    ledger_tail = ""
    if ledger.exists():
        lines = ledger.read_text(encoding="utf-8").splitlines()
        ledger_tail = "\n".join(lines[-100:])
    # editable routine files by directory (stage modules + state). General rules are not
    # here: they live in the library, edited on the Library tab, shared by every holder.
    files = {}
    for sub in ("stages", "state"):
        subdir = d / sub
        files[sub] = ([p.name for p in sorted(subdir.iterdir())
                       if p.is_file() and p.suffix == ".md"]
                      if subdir.is_dir() else [])
    # the two permission layers: all library conduct docs → toggle list (held ones are
    # this routine's), plus the machine-enforced capabilities mapping + its vocabulary
    permissions, capabilities = permission_layers_detail(server, info.cfg)
    in_library = bool(info.cfg.workflow_slug) and \
        (server.libraries_home / "workflows" / f"{info.cfg.workflow_slug}.py").exists()
    monthly = monthly_spend(server)
    lane_of = lanes.scheduled_lane_by_member(server.routines_home)
    lane = lane_of.get(info.slug)
    # uncensored-referral audit: how often a turn/llm call was answered by the uncensored
    # model (durable stream; the current month rides spend.current.referrals)
    referrals_total = sum(int(c.get("referrals") or 0)
                          for c in (monthly["by_routine"].get(slug) or {}).values())
    return {
        **_card(request, info, monthly=monthly, lane_of=lane_of),
        # `config_problems` adds what the loader cannot see the catalog to report: a stale model
        # role that kills every run at turn 0 (F643, rsched/config/rolechecks.py).
        "problems": [*info.problems, *rolechecks.config_problems(server, info.cfg)],
        "referrals_total": referrals_total,
        "schedule_friendly": (schedule.cron_to_friendly(info.cfg.cron) if info.cfg.enabled
                              else {"frequency": "disabled"}),
        "server_tz": timezone.server_tz(),
        # D141 (operator, 2026-09-21: "on the config page beside the schedule"): the
        # pre-engine admission gate. It belongs to the schedule payload because it decides
        # WHETHER a scheduled fire becomes a run at all — the config page renders it inside
        # the Schedule section, saved by that section's one save button.
        "run_gate": info.cfg.run_gate.model_dump(),
        # D71: set when a SCHEDULED lane contains this routine — its own cron is
        # suppressed and the Schedule dropdown renders the "lane managed" state, linking to
        # the lane. At most one lane can match: membership is exclusive (rsched.fleet.lanes). The
        # same lookup the card's schedule fields read, so the two can never disagree.
        "lane_managed": {"id": lane["id"], "name": lane["name"]} if lane else None,
        # Provenance is a CLAIM ("generated from") — in_library says whether the referenced
        # pattern actually exists in the current library, so the UI never implies a findable
        # workflow that isn't there (hand-authored recipes carry an empty slug).
        "workflow_ref": {"slug": info.cfg.workflow_slug, "commit": info.cfg.workflow_commit,
                         "in_library": in_library},
        # Per-routine model roles (main/tool_call/uncensored) — each a catalog model NAME, or null
        # for the server system_model; `catalog` fills the picker. The two decision roles name a
        # DECISION model (null → the instance's defaults); their pickers read `decision_catalog`.
        "models": {k: (info.cfg.models.get(k) or None) for k in ROUTINE_MODEL_ROLES},
        "catalog": list(server.models.keys()),
        "system_model": server.system_model or None,
        **decision_picker(server), **effort_picker(server, info.cfg),
        # OAuth connection bindings {provider: account}; the picker's options come from
        # GET /api/settings/oauth (the connected accounts).
        "connections": dict(info.cfg.connections),
        # Grant-decision rows (entities.py ids → bool): secret exposure (`secret:<NAME>`,
        # true/false — absent is asked on first use, D39) plus the deny-forever tombstones
        # for every other entity class. The store names for the secret editor come from
        # GET /api/settings/secrets.
        "grants": dict(info.cfg.grants),
        # Remote-machine bindings (catalog machine names) + the catalog for the picker; details
        # come from GET /api/settings/machines. A binding to a machine no longer in the catalog
        # is kept as-is (resolves to nothing at run time) — the UI flags it.
        "machines": list(info.cfg.machines),
        "machine_catalog": privilege.catalog_rows(server),
        "root_check": info.cfg.root_check,
        "deliberation": info.cfg.deliberation,
        # The ESCALATION LADDER, split across its two authority classes (docs/architecture.md):
        # `ladder` is CONFIG — whether a run of this routine is supervised at all and the
        # ladder's height in rungs (the recursion limit) — because authority over being watched
        # is the user's, so it saves through the accept bar. The two TURN knobs are tuning
        # (recipe-classed), so a meta-routine may re-level them on evidence. `oversight_turns`
        # is the stored value or null, and null means DERIVED (`n // 2 + 1`, floored) not unset.
        "ladder": {**DEFAULT_LADDER, **(info.cfg.ladder or {})},
        "ladder_turn_interval": (info.cfg.tuning.get("ladder_turn_interval")
                                 or DEFAULT_TURN_INTERVAL),
        "oversight_turns": info.cfg.tuning.get("oversight_turns"),
        "oversight_turns_derived": oversight_turns_for(
            int(info.cfg.tuning.get("ladder_turn_interval") or DEFAULT_TURN_INTERVAL)),
        "max_child_depth": info.cfg.budgets.get("max_child_depth"),
        # The general rules binding this routine — routine.yaml's `rules:` IS the state
        # (see rules.py); the picker's options come from GET /api/library (`rules`).
        "rules": list(info.cfg.rules),
        # event triggers (webhook now): config rows + fire ledger + hook URL paths — the
        # Triggers card renders these; CRUD lives in api_hooks
        "triggers": triggers_mod.describe_triggers(server.routines_home, slug,
                                                   info.cfg.triggers),
        "permissions": permissions,
        "capabilities": capabilities,
        # the job layer (rsched/fleet/jobs.py): on, the overview carries the routine's task list,
        # read from GET …/jobs — the payload says only whether there is one to read
        "jobs_enabled": layer_on(info.cfg),
        "ledger_tail": ledger_tail,
        "files": files,
        "questions": info.open_questions,
        # each row carries the WINDOW its turn count belongs to (readmodels/run_view/rows.run_row,
        # F564/D155) + the GATE verdict that decided that fire (runs/gate_history, R2764) —
        # None for a fire no gate judged
        "runs": [{**run_row(r), "gate": gate_verdict(r.dir)} for r in info.runs[:50]],
        "budgets": info.cfg.budgets,
        "keep_runs": info.cfg.keep_runs,
        # fs roots resolve to absolute server paths on load; the editor shows + saves those.
        "fs_read_roots": [str(p) for p in info.cfg.fs_read_roots],
        "fs_write_roots": [str(p) for p in info.cfg.fs_write_roots],
    }


@router.get("/routines/{slug}/health")
def recipe_health(request: Request, slug: str) -> dict:
    """The Recipe health section of a routine's development view (#/changes/<slug>): runs
    bucketed by the recipe commit that produced
    them (stamped by the engine; pre-stamp history is date-attributed) with the regression
    evaluation of the newest recipe change; `trend`, the same evaluation over the last two
    run WINDOWS regardless of version — what a shared library revision moves and no recipe
    commit records; and `endings`, which partials a budget forced + `corrected` (F637/F703).
    Flag-first: reverting is the user's explicit POST below, never automatic.
    """
    from rsched.measures.run_health import routine_health

    info = _info(request, slug)
    return routine_health(_state(request).server, info.cfg.dir, slug)


class RevertBody(BaseModel):
    commit: str


@router.post("/routines/{slug}/recipe/revert")
def revert_recipe(request: Request, slug: str, body: RevertBody) -> dict:
    """One-click rollback of a recipe change: restore main.md / stages/ / tuning.yaml
    to their state just before `commit` and commit only those paths —
    routine.yaml (the user's config) and state files are never touched. Queued while a run
    is active and applied when it ends (D78-A), by the same `recipe_versions.revert_recipe`.
    """
    from rsched.library.recipe_versions import RecipeError
    from rsched.library.recipe_versions import revert_recipe as do_revert

    info = _info(request, slug)

    def _apply() -> dict:
        try:
            result = do_revert(info.cfg.dir, body.commit,
                               routines_home=_state(request).server.routines_home)
        except RecipeError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True, **result}

    # D78-A: queue while a run is active (apply at run end) instead of a 409 busy toast
    return queue_or_apply(request, info, "recipe_revert", {"commit": body.commit}, _apply)


@router.get("/routines/{slug}/phasegraph")
def phasegraph(request: Request, slug: str) -> dict:
    """The routine's PHASE graph (its stage modules, in main.md mention order) + the current
    phase (the stage module the latest run last read) — the UI's live diagram; transitions
    arrive over the run tail's `state` events. Naming: CLAUDE.md "Phase, stage, state".
    """
    from rsched.readmodels.run_view.phases import phase_graph

    info = _info(request, slug)
    return phase_graph(info.cfg.dir)


@router.get("/routines/{slug}/recipe")
def recipe(request: Request, slug: str) -> dict:
    """The routine's recipe as a navigable tree — main.md + stage modules (in Run-flow order),
    each with its heading outline. Powers the routine page's file browser; edits still go
    through the generic /file endpoint.
    """
    from rsched.library.stages import recipe_tree

    info = _info(request, slug)
    return recipe_tree(info.cfg.dir)
