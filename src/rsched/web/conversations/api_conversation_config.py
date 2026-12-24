"""Reading and EDITING a conversation's config.

Split out of `api_conversations.py` (F393): talking to a conversation is one job, changing what
it is allowed to do is another.

Unlike routine edits these are never blocked by an active run — the engine reads `routine.yaml`
only at boot, each reply is its own boot, and a conversation dir has no git commit to race. What
a LIVE reply does with a change is `configflow`'s one classification (F337): the live-classified
fields are adopted at its next turn boundary, and it is told about the rest.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from rsched.config import ROUTINE_MODEL_ROLES
from rsched.config.base import DEFAULT_LADDER
from rsched.core.paths import atomic_write_yaml, read_yaml
from rsched.endpoints.model_fit import window_meta
from rsched.engine.oversight.ladder import DEFAULT_TURN_INTERVAL, oversight_turns_for
from rsched.machines import machine_privilege
from rsched.permissions.rootmodes import RootCheck
from rsched.readmodels import playbook_offer
from rsched.runs import conversations as conv_mod
from rsched.settings.config_fields import (
    BudgetsPatch,
    clean_tags,
    decision_picker,
    effort_picker,
    validate_connections,
    validate_efforts,
    validate_machines,
    validate_models,
    validate_roots,
)
from rsched.settings.patch_merge import TUNING_FIELDS, apply_ladder, apply_tuning
from rsched.web.routines.api_routine_edit import (
    PermissionsBody,
    RulesBody,
    apply_rule_edit,
    resolve_permission_layers,
)
from rsched.web.routines.routines_common import (
    active_run_dir,
    permission_layers_detail,
    signal_config_change,
)

from .api_background import list_background_rows
from .conversations_common import (
    _item,
    conversation_info,
)

router = APIRouter(tags=["conversation-config"])


def _raw_roots(conv_dir, key: str) -> list[str]:
    """A root list as routine.yaml literally carries it (~ unexpanded) — what the UI shows
    and what the PATCH below edits, so display and write stay in one string domain.
    """
    raw = read_yaml(conv_dir / "routine.yaml", {})
    return [str(r) for r in raw.get(key) or []]


@router.get("/conversations/{slug}")
def detail(request: Request, slug: str) -> dict:
    info = conversation_info(request, slug)
    server = request.app.state.server
    permissions, capabilities = permission_layers_detail(
        server, info.cfg, routine_only=conv_mod.ROUTINE_ONLY_PERMISSIONS)
    return {
        **_item(info),
        "description": info.cfg.description,
        "instruction": (info.cfg.dir / "instruction.md").read_text(encoding="utf-8")
        if (info.cfg.dir / "instruction.md").exists() else "",
        "workdir": str(info.cfg.fs_write_roots[0]) if info.cfg.fs_write_roots else "",
        # D70: the full folder-access lists (workdir is write_roots[0] by convention) —
        # the raw config strings, so the UI shows what the file says (~ kept, not expanded)
        "fs_read_roots": _raw_roots(info.cfg.dir, "fs_read_roots"),
        "fs_write_roots": _raw_roots(info.cfg.dir, "fs_write_roots"),
        "playbook": info.cfg.playbook_slug or None,   # bound source → Update-playbook button
        # D175 (operator, 2026-10-10, option c): the finish flow OFFERS to distil a playbook
        # when the conversation did substantial work. The predicate and its reason line live
        # in playbook_offer so one testable reader answers for every surface that asks.
        "playbook_offer": playbook_offer.offer(
            info, bound_playbook=info.cfg.playbook_slug or None),
        # Model roles are catalog model NAMES (null → system_model fallback);
        # `catalog` = the picker, `catalog_meta` its per-model window sizing (R112/R128:
        # the picker shows what fits instead of letting an impossible pick die at reply #1).
        "models": {k: (info.cfg.models.get(k) or None) for k in ROUTINE_MODEL_ROLES},
        **effort_picker(server, info.cfg),
        "system_model": server.system_model or None,
        **decision_picker(server),
        "catalog": list(server.models.keys()),
        "catalog_meta": window_meta(server),
        # OAuth connection bindings {provider: account} — a conversation binds connections
        # exactly like a routine (it is routine-shaped; the engine injects the token from
        # routine.yaml `connections:` either way). The picker's options come from
        # GET /api/settings/oauth. D55: closes R70 (a conversation could not bind Google).
        "connections": dict(info.cfg.connections),
        # Remote-machine bindings + the catalog for the picker — the same card the routine
        # page mounts (D102, R475/R496: a conversation had no surface to bind a machine, so
        # RSCHED_MACHINES stayed empty however many grants it held). Stale bindings are
        # kept, like routines: the UI flags them clearable.
        "machines": list(info.cfg.machines),
        "machine_catalog": machine_privilege.catalog_rows(server),
        "root_check": info.cfg.root_check,
        "permissions": permissions,
        "capabilities": capabilities,
        "rules": list(info.cfg.rules),
        "budgets": info.cfg.budgets,
        "deliberation": info.cfg.deliberation,
        # D216 (d): the ESCALATION LADDER, served exactly as the routine page serves it — the
        # same split across two authority classes. `ladder` is CONFIG (whether this thread's
        # replies are supervised and how high the ladder may go), the two TURN knobs are tuning
        # (recipe-classed, so a meta-routine may re-level them on evidence). `oversight_turns`
        # null means DERIVED (`n // 2 + 1`, floored), not unset — hence the derived value
        # beside it, which is what a blank field falls back to.
        "ladder": {**DEFAULT_LADDER, **(info.cfg.ladder or {})},
        "ladder_turn_interval": (info.cfg.tuning.get("ladder_turn_interval")
                                 or DEFAULT_TURN_INTERVAL),
        "oversight_turns": info.cfg.tuning.get("oversight_turns"),
        "oversight_turns_derived": oversight_turns_for(
            int(info.cfg.tuning.get("ladder_turn_interval") or DEFAULT_TURN_INTERVAL)),
        "max_child_depth": info.cfg.budgets.get("max_child_depth"),
        # D258: what the person ASKED FOR (engine/goals/goals.py) and whether the NEWEST reply
        # declared itself final — the rail's goals card. Both come off that run's status, so the
        # card needs no read of its own; `final` is null for a conversation no reply has declared
        # on.
        "goals": list(info.last_run.goals) if info.last_run else [],
        "final": info.last_run.final if info.last_run else None,
        "runs": [{"run_id": r.run_id, "ts": r.ts, "state": r.state} for r in info.runs],
        "background": list_background_rows(request, slug),
        "problems": info.problems,
    }

class ConversationPatch(BaseModel):
    # forbid unknown keys, like RoutinePatch: a silently-dropped stray reads as "saved"
    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    tags: list[str] | None = None
    workdir: str | None = None
    budgets: BudgetsPatch | None = None   # the runaway backstops, by name (config_fields)
    models: dict | None = None
    efforts: dict | None = None       # {main|tool_call|uncensored: level} — REPLACE wholesale
    machines: list[str] | None = None   # catalog machine names (D102) — REPLACE wholesale
    root_check: RootCheck | None = None   # what a root login's run risk-rates (rootmodes)
    connections: dict | None = None   # {provider: account} — bound OAuth connections (D55)
    deliberation: str | None = None   # DELIBERATION_LEVELS — applies at the next reply
    fs_read_roots: list[str] | None = None    # D82: full folder-access lists — REPLACE
    fs_write_roots: list[str] | None = None   # wholesale (workdir stays write_roots[0])
    # D216 (d): the escalation ladder. `ladder` is CONFIG (a PARTIAL block — the switch toggles
    # `enabled` without resending the rung height), the two knobs are TUNING.
    ladder: dict | None = None
    ladder_turn_interval: int | None = None
    oversight_turns: int | None = None

@router.patch("/conversations/{slug}")
def patch_conversation(request: Request, slug: str, patch: ConversationPatch) -> dict:
    """Unlike routine config edits (409 while a run is active), conversation edits are never
    blocked: the engine reads routine.yaml only at run boot, each reply is its own boot, and a
    conversation dir has no git commit to race — so refusing during a live reply would only add
    friction. What a live reply DOES with the change is `configflow`'s one classification (F337):
    the live-classified fields are adopted at its next turn boundary, and it is told about the
    rest as taking effect at the next reply.
    """
    info = conversation_info(request, slug)
    updates = patch.model_dump(exclude_none=True)
    path = info.cfg.dir / "routine.yaml"
    raw = read_yaml(path, {})
    if "title" in updates:
        raw["name"] = raw["description"] = updates["title"].strip() or info.cfg.name
    if "tags" in updates:
        raw["tags"] = clean_tags(updates["tags"])
    if "workdir" in updates:
        # The workdir is BY CONVENTION the first write root. Replace that slot only —
        # folder grants beyond it (D70 create-time roots, allow-forever fs decisions)
        # must survive a project-directory change, not be wiped by it.
        wd = updates["workdir"].strip()
        if wd:
            validate_roots("workdir", [wd])
        prev = next(iter(raw.get("fs_write_roots") or []), None)
        for key in ("fs_read_roots", "fs_write_roots"):
            roots = [str(r) for r in raw.get(key) or []]
            roots = [r for r in roots if r not in (prev, wd)]
            raw[key] = ([wd] if wd else []) + roots
    # D82: the header panel edits the FULL folder-access lists — REPLACE wholesale, same
    # enforcer as the routine page's save path (config_fields.validate_roots),
    # the credential-store refusal included. Placed AFTER the workdir slot-swap so a request
    # carrying both (the UI sends one or the other) lands on the explicit lists. Like every
    # conversation config edit, the change reaches the NEXT reply's boot — a live reply keeps
    # the roots it booted with.
    for roots_key in ("fs_read_roots", "fs_write_roots"):
        if roots_key in updates:
            raw[roots_key] = validate_roots(roots_key, updates[roots_key],
                                            current=raw.get(roots_key))
    # Every one of these five is validated by `web/config_fields`, which both this PATCH and
    # the routine PATCH call: a conversation is routine-shaped, and two copies of one check
    # drift (the window-fit refusal lived here alone, so a ROUTINE could be bound to a model
    # that cannot run a single turn and found out at 3am).
    if "budgets" in updates:
        raw.setdefault("budgets", {}).update(updates["budgets"])
    if "models" in updates:
        raw["models"] = validate_models(request.app.state.server, updates["models"])
    if "efforts" in updates:
        raw["efforts"] = validate_efforts(updates["efforts"])
    if "connections" in updates:
        raw["connections"] = validate_connections(updates["connections"])
    if "machines" in updates:
        raw["machines"] = validate_machines(request.app.state.server, updates["machines"])
    if "root_check" in updates:
        raw["root_check"] = updates["root_check"]
    repaired: list[str] = []
    # D216 (d): `ladder` is CONFIG and merges into routine.yaml through the SAME applier the
    # routine PATCH uses — it refuses a bad value rather than letting the loader degrade it
    # toward OFF, which is what makes "saved" honest here.
    if "ladder" in updates:
        repaired += apply_ladder(raw, dict(updates))
    # The TUNING keys (recipe-classed: tuning.yaml, never the user's routine.yaml) go through
    # the one shared validator+writer, so a conversation's floors are the engine's own.
    # F759: it names what `load_tuning`'s vocabulary dropped — a renamed key is cleared by an
    # ordinary save, and SAID, here too.
    if tuning := {k: updates[k] for k in TUNING_FIELDS if k in updates}:
        repaired += apply_tuning(info.cfg.dir, tuning)
    if set(updates) - set(TUNING_FIELDS):   # a tuning-only patch never rewrites routine.yaml
        atomic_write_yaml(path, raw)
    # F337: a reply already in flight booted from the OLD config. Tell it what changed and
    # which half reaches it now — the same one classification the routine page's PATCH uses,
    # so "I changed it mid-reply" means the same thing in both homes.
    live = signal_config_change(info, list(updates), updates)
    return {"ok": True, "updated": list(updates),
            **({"told_live_run": True} if live else {}),
            **({"repaired": repaired} if repaired else {})}

@router.post("/conversations/{slug}/rules")
def set_conversation_rules(request: Request, slug: str, body: RulesBody) -> dict:
    """Bind/unbind this conversation's general rules — the same implementation routines
    use. A conversation is where this matters most: the work shifts topic mid-thread, and
    a newly bound rule reaches the reply already in flight (control.json) as well as every
    reply after it.
    """
    info = conversation_info(request, slug)
    return apply_rule_edit(request, info.cfg.dir, body, active_run_dir(info))

@router.put("/conversations/{slug}/permissions")
def set_permissions(request: Request, slug: str, body: PermissionsBody) -> dict:
    """No active-reply guard: like the PATCH above, a conversation reads routine.yaml only at
    each reply's boot, so a permission/capability edit lands on the NEXT reply — blocking on a
    live reply would only add friction. A reply in flight is TOLD so (F337), as the PATCH and
    the routine side's PATCH tell theirs; this route used to stay silent.
    """
    info = conversation_info(request, slug)
    active, caps = resolve_permission_layers(request.app.state.server, body,
                                             info.cfg.capabilities or {})
    path = info.cfg.dir / "routine.yaml"
    raw = read_yaml(path, {})
    raw["permissions"] = active
    raw["capabilities"] = caps
    atomic_write_yaml(path, raw)
    live = signal_config_change(info, ["permissions", "capabilities"],
                                {"permissions": active, "capabilities": caps})
    return {"ok": True, "active": active, "capabilities": caps,
            **({"told_live_run": True} if live else {})}
