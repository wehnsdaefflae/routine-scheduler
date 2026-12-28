"""Editing a conversation's config: the PATCH, its general rules, and its permission layers.

No edit here waits for a reply to end, unlike a routine's: each reply reads `routine.yaml` once,
at its own boot, and a conversation dir has no git commit to race. A reply already in flight is
TOLD what changed — it adopts the fields `configflow` classifies as live at its next turn
boundary, and the next reply boots with the rest.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from rsched.config.base import TUNING_KEYS
from rsched.core.paths import atomic_write_yaml, read_yaml
from rsched.settings.config_fields import (
    clean_tags,
    validate_connections,
    validate_efforts,
    validate_machines,
    validate_models,
    validate_roots,
)
from rsched.settings.patch_merge import apply_ladder, apply_tuning
from rsched.settings.patchmodels import ConversationPatch
from rsched.web.routines.authority import (
    PermissionsBody,
    RulesBody,
    apply_rule_edit,
    resolve_permission_layers,
)
from rsched.web.routines.live_signal import active_run_dir
from rsched.web.routines.lookup import conversation_info

from .common import told_live_run

router = APIRouter(tags=["conversation-config"])

_ROOT_KEYS = ("fs_read_roots", "fs_write_roots")


@router.patch("/conversations/{slug}")
def patch_conversation(request: Request, slug: str, patch: ConversationPatch) -> dict:
    """Save the sent fields, every one validated before `routine.yaml` is written. `updated`
    lists them; `repaired` names what the ladder and tuning writers dropped from the file.
    """
    info = conversation_info(request, slug)
    server = request.app.state.server
    updates = patch.model_dump(exclude_none=True)
    path = info.cfg.dir / "routine.yaml"
    raw = read_yaml(path, {})
    if "title" in updates:
        raw["name"] = raw["description"] = updates["title"].strip() or info.cfg.name
    if "tags" in updates:
        raw["tags"] = clean_tags(updates["tags"])
    if "workdir" in updates:
        _swap_workdir(raw, updates["workdir"].strip())
    # after the workdir, so a patch carrying both lands on the explicit lists
    for key in _ROOT_KEYS:
        if key in updates:
            raw[key] = validate_roots(key, updates[key], current=raw.get(key))
    if "budgets" in updates:
        raw.setdefault("budgets", {}).update(updates["budgets"])
    if "models" in updates:
        raw["models"] = validate_models(server, updates["models"],
                                        stored=raw.get("models"))
    if "efforts" in updates:
        raw["efforts"] = validate_efforts(updates["efforts"])
    if "connections" in updates:
        raw["connections"] = validate_connections(updates["connections"])
    if "machines" in updates:
        raw["machines"] = validate_machines(server, updates["machines"])
    if "root_check" in updates:
        raw["root_check"] = updates["root_check"]
    if "isolation" in updates:
        raw["isolation"] = updates["isolation"]
    repaired: list[str] = []
    if "ladder" in updates:
        repaired += apply_ladder(raw, dict(updates))
    # tuning lives in tuning.yaml: a patch of nothing else leaves routine.yaml alone
    if tuning := {k: updates[k] for k in TUNING_KEYS if k in updates}:
        repaired += apply_tuning(info.cfg.dir, tuning)
    if set(updates) - set(TUNING_KEYS):
        atomic_write_yaml(path, raw)
    return {"ok": True, "updated": list(updates),
            **told_live_run(info, list(updates), updates),
            **({"repaired": repaired} if repaired else {})}


def _swap_workdir(raw: dict, workdir: str) -> None:
    """Make `workdir` the project directory — by convention the first write root, readable too —
    or have none when it is blank. Only that slot changes: every other folder grant survives.
    """
    if workdir:
        validate_roots("workdir", [workdir])
    previous = next(iter(raw.get("fs_write_roots") or []), None)
    for key in _ROOT_KEYS:
        others = [r for r in map(str, raw.get(key) or []) if r not in (previous, workdir)]
        raw[key] = [workdir, *others] if workdir else others


@router.post("/conversations/{slug}/rules")
def set_conversation_rules(request: Request, slug: str, body: RulesBody) -> dict:
    """Bind or unbind general rules, reaching a reply in flight as well as every later one."""
    info = conversation_info(request, slug)
    return apply_rule_edit(request, info.cfg.dir, body, active_run_dir(info))


@router.put("/conversations/{slug}/permissions")
def set_permissions(request: Request, slug: str, body: PermissionsBody) -> dict:
    """Replace the held permission docs and the capabilities they floor."""
    info = conversation_info(request, slug)
    active, caps = resolve_permission_layers(request.app.state.server, body,
                                             info.cfg.capabilities or {})
    path = info.cfg.dir / "routine.yaml"
    layers = {"permissions": active, "capabilities": caps}
    atomic_write_yaml(path, {**read_yaml(path, {}), **layers})
    return {"ok": True, "active": active, "capabilities": caps,
            **told_live_run(info, list(layers), layers)}
