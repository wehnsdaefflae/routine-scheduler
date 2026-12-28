"""One routine's page: everything its config, its recipe directory and its runs say about it, and
the setup surface naming what it still needs.

The payload is the dashboard card plus the routine's own depth, so the grid and the page cannot
disagree about what a card says.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request

from rsched.config import (
    ROUTINE_MODEL_ROLES,
    RoutineConfig,
    ServerConfig,
    rolechecks,
    schedule,
    timezone,
)
from rsched.config.base import DEFAULT_LADDER, DEFAULT_TURN_INTERVAL
from rsched.engine.oversight.ladder import oversight_turns_for
from rsched.fleet import lanes
from rsched.machines import privilege
from rsched.readmodels.run_view.rows import run_row
from rsched.readmodels.stats.spend import monthly_spend
from rsched.runs import isolation
from rsched.runs.gate_history import verdict as gate_verdict
from rsched.scheduling import triggers as triggers_mod
from rsched.settings.config_fields import decision_picker, effort_picker
from rsched.setup.surface import routine_surface

from .authority import permission_layers_detail
from .cards import lane_ref, routine_card
from .jobs import layer_on
from .lookup import routine_info, server_of

router = APIRouter(tags=["routines"])

#: How much of the ledger and of the run history the page carries.
LEDGER_TAIL_LINES = 100
RUNS_N = 50


@router.get("/routines/{slug}/surface")
def routine_setup_surface(request: Request, slug: str) -> dict:
    """What this routine still needs. Derived on every call: the library moves under a routine, so
    a stored answer would go stale.
    """
    return routine_surface(server_of(request), routine_info(request, slug).cfg)


def _ledger_tail(routine_dir: Path) -> str:
    ledger = routine_dir / "LEDGER.md"
    if not ledger.exists():
        return ""
    return "\n".join(ledger.read_text(encoding="utf-8").splitlines()[-LEDGER_TAIL_LINES:])


def _markdown_files(directory: Path) -> list[str]:
    if not directory.is_dir():
        return []
    return [p.name for p in sorted(directory.iterdir()) if p.is_file() and p.suffix == ".md"]


def _workflow_ref(server: ServerConfig, cfg: RoutineConfig) -> dict:
    """The workflow the recipe was generated from. That is a claim, so `in_library` says whether
    it is still there to be found.
    """
    in_library = bool(cfg.workflow_slug) and \
        (server.libraries_home / "workflows" / f"{cfg.workflow_slug}.py").exists()
    return {"slug": cfg.workflow_slug, "commit": cfg.workflow_commit, "in_library": in_library}


def _ladder_fields(cfg: RoutineConfig) -> dict:
    """The escalation ladder across its two authority classes: `ladder` is the user's config, the
    turn knobs are the recipe's tuning. A null `oversight_turns` means DERIVED, so the derived
    number is served beside it.
    """
    interval = cfg.tuning.get("ladder_turn_interval") or DEFAULT_TURN_INTERVAL
    return {"ladder": {**DEFAULT_LADDER, **(cfg.ladder or {})},
            "ladder_turn_interval": interval,
            "oversight_turns": cfg.tuning.get("oversight_turns"),
            "oversight_turns_derived": oversight_turns_for(int(interval)),
            "max_child_depth": cfg.budgets.get("max_child_depth")}


@router.get("/routines/{slug}")
def routine_detail(request: Request, slug: str) -> dict:
    info = routine_info(request, slug)
    cfg = info.cfg
    server = server_of(request)
    permissions, capabilities = permission_layers_detail(
        server, cfg.permissions, cfg.capabilities or {})
    monthly = monthly_spend(server)
    lane_of = lanes.scheduled_lane_by_member(server.routines_home)
    return {
        **routine_card(request, info, monthly=monthly, lane_of=lane_of),
        # what the loader cannot see: the model catalog, and whether a run may start at all
        "problems": [*info.problems, *rolechecks.config_problems(server, cfg),
                     *filter(None, [isolation.refusal(server, cfg)])],
        # how often a refused turn was answered by the uncensored model
        "referrals_total": sum(int(c.get("referrals") or 0)
                               for c in (monthly["by_routine"].get(slug) or {}).values()),
        "schedule_friendly": (schedule.cron_to_friendly(cfg.cron) if cfg.enabled
                              else {"frequency": "disabled"}),
        "server_tz": timezone.server_tz(),
        "run_gate": cfg.run_gate.model_dump(),
        # set when a scheduled lane fires this routine, so its own cron decides nothing
        "lane_managed": lane_ref(lane_of.get(info.slug)),
        "workflow_ref": _workflow_ref(server, cfg),
        # a role's catalog model name, or null for the server's default
        "models": {k: (cfg.models.get(k) or None) for k in ROUTINE_MODEL_ROLES},
        "catalog": list(server.models.keys()),
        "system_model": server.system_model or None,
        **decision_picker(server), **effort_picker(server, cfg),
        "connections": dict(cfg.connections),
        "grants": dict(cfg.grants),
        # a binding to a machine no longer in the catalog is kept; the page flags it
        "machines": list(cfg.machines),
        "machine_catalog": privilege.catalog_rows(server),
        "root_check": cfg.root_check,
        "isolation": cfg.isolation,
        "deliberation": cfg.deliberation,
        **_ladder_fields(cfg),
        "rules": list(cfg.rules),
        "triggers": triggers_mod.describe_triggers(server.routines_home, slug, cfg.triggers),
        "permissions": permissions,
        "capabilities": capabilities,
        "jobs_enabled": layer_on(cfg),
        "ledger_tail": _ledger_tail(cfg.dir),
        "files": {sub: _markdown_files(cfg.dir / sub) for sub in ("stages", "state")},
        "questions": info.open_questions,
        # `gate` is the verdict that decided that fire, null when no gate judged it
        "runs": [{**run_row(r), "gate": gate_verdict(r.dir)} for r in info.runs[:RUNS_N]],
        "budgets": cfg.budgets,
        "keep_runs": cfg.keep_runs,
        "fs_read_roots": [str(p) for p in cfg.fs_read_roots],
        "fs_write_roots": [str(p) for p in cfg.fs_write_roots],
    }
