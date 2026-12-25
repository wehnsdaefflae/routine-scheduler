"""`PATCH /routines/{slug}`: the one validated writer of a routine's config.

A run never writes its own `routine.yaml`, so every change comes through `apply_updates` — from
this route, the settings page's accept, and the drain that applies a run's own proposals. Every
field is judged before anything is written, so a refused patch has changed nothing. The request
model is `settings/patchmodels.RoutinePatch`, which refuses an unknown key; the filing checks
below the web layer judge a proposal by the same model.
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI, HTTPException, Request

from rsched.config import ServerConfig, timezone
from rsched.config.base import TUNING_KEYS
from rsched.core.paths import read_yaml
from rsched.library import patterns
from rsched.library import rules as rules_mod
from rsched.permissions.entities import normalize_grants
from rsched.runs import registry
from rsched.settings.config_fields import (
    clean_tags,
    friendly_cron,
    validate_keep_runs,
    validate_roots,
    validate_shared_reminders,
)
from rsched.settings.patch_merge import (
    apply_bindings,
    apply_ladder,
    apply_run_gate,
    apply_tuning,
    validate_tuning,
    without_triggers,
)
from rsched.settings.patchmodels import RoutinePatch

from .authority import PermissionsBody, resolve_permission_layers
from .config_write import commit_config, write_routine_config
from .live_signal import signal_config_change
from .lookup import routine_info

router = APIRouter(tags=["routine-patch"])

# A tuning key RoutinePatch does not declare can never be saved, and nothing would say why. The
# two lists live in different files, so they are held together at import. This is also the one
# static reference to those fields, which are otherwise read through a loop over TUNING_KEYS.
assert not set(TUNING_KEYS) - set(RoutinePatch.model_fields), (  # noqa: S101
    f"tuning keys missing from RoutinePatch: "
    f"{sorted(set(TUNING_KEYS) - set(RoutinePatch.model_fields))}")


# Each applier below moves the keys it knows from `updates` into `raw`, the routine.yaml about to
# be written, or refuses them. What none of them pops, `apply_updates` merges as it stands.


def _apply_grants(raw: dict, updates: dict) -> None:
    """`grants` replaces the decision rows wholesale: removing one returns that entity to
    undecided.
    """
    if "grants" not in updates:
        return
    grants, problems = normalize_grants(updates.pop("grants") or {})
    if problems:
        raise HTTPException(400, "; ".join(problems))
    raw["grants"] = grants


def _apply_permissions(server: ServerConfig, info: registry.RoutineInfo, raw: dict,
                       updates: dict) -> None:
    """`permissions` (the whole held set) and `capabilities`, through the resolver every
    permissions editor uses. Never the generic merge: that would write a mapping able to
    contradict the docs held. A patch naming one of the two keeps the other as the base.
    """
    if "permissions" not in updates and "capabilities" not in updates:
        return
    docs = updates.pop("permissions", None)
    caps = updates.pop("capabilities", None)
    if docs is None:
        docs = list(info.cfg.permissions or [])
    if not isinstance(docs, list) or any(not isinstance(p, str) for p in docs):
        raise HTTPException(400, "permissions: must be a list of permission-doc slugs")
    if caps is not None and not isinstance(caps, dict):
        raise HTTPException(400, "capabilities: must be a mapping")
    raw["permissions"], raw["capabilities"] = resolve_permission_layers(
        server, PermissionsBody(active=docs, capabilities=caps), info.cfg.capabilities or {})


def _apply_library_references(server: ServerConfig, raw: dict, updates: dict) -> None:
    """`pattern`, the settings pattern the routine is read against ("" follows none), and
    `shared_reminders`, the library's reminders it reads. An empty value removes the key, so
    "none" has one spelling.
    """
    if "pattern" in updates:
        want = (updates.pop("pattern") or "").strip()
        if not want:
            raw.pop("pattern", None)
        elif patterns.document(server.libraries_home, want) is None:
            raise HTTPException(400, f"no settings pattern {want!r} in the library")
        else:
            raw["pattern"] = want
    if "shared_reminders" in updates:
        want_ids = [str(r) for r in updates.pop("shared_reminders") or []]
        validate_shared_reminders(server, want_ids)
        if want_ids:
            raw["shared_reminders"] = sorted(set(want_ids))
        else:
            raw.pop("shared_reminders", None)


def _apply_rules(server: ServerConfig, info: registry.RoutineInfo, raw: dict,
                 updates: dict) -> None:
    """`rules` is the whole set the routine should hold. Rules it keeps stay in their order, new
    ones follow. Only a NEW slug must be in the library, so a rule since removed there does not
    block an unrelated change.
    """
    if "rules" not in updates:
        return
    want = updates.pop("rules") or []
    if not isinstance(want, list) or any(not isinstance(r, str) for r in want):
        raise HTTPException(400, "rules: must be a list of rule slugs")
    held = rules_mod.current_rules(info.cfg.dir)
    added = [r for r in dict.fromkeys(want) if r not in held]
    if missing := rules_mod.unknown(server.rules_home, added):
        raise HTTPException(400, f"unknown rule: {missing[0]!r}")
    raw["rules"] = [r for r in held if r in want] + added


def _apply_resources(raw: dict, updates: dict) -> None:
    """Retention, the folder roots and the schedule.

    A friendly cadence also moves `enabled` — "disabled" switches the routine off, any other on —
    unless the patch names `enabled` itself, which the final merge then writes over it.
    """
    if "keep_runs" in updates:
        n = updates.pop("keep_runs")
        validate_keep_runs(n)
        raw.setdefault("retention", {})["keep_runs"] = n
    for key in ("fs_read_roots", "fs_write_roots"):
        if key in updates:
            # judged against what the file holds, so a guarded root can be narrowed, never widened
            raw[key] = validate_roots(key, updates.pop(key), current=raw.get(key))
    if "schedule" in updates:
        spec = updates.pop("schedule") or {}
        raw.setdefault("schedule", {})
        if "friendly" in spec:
            friendly = spec.pop("friendly")
            raw["schedule"].update(cron=friendly_cron(friendly), tz=timezone.server_tz())
            raw["enabled"] = friendly.get("frequency") != "disabled"
        raw["schedule"].update(spec)


def patch_updates(patch: RoutinePatch) -> dict:
    """The fields a patch SENT, as `apply_updates` takes them: an absent field is no change, and
    a `run_gate` carries only the keys it named.
    """
    updates = patch.model_dump(exclude_none=True)
    if patch.run_gate is not None:
        updates["run_gate"] = patch.run_gate.model_dump(exclude_unset=True)
    return updates


@router.patch("/routines/{slug}")
def patch_routine(request: Request, slug: str, patch: RoutinePatch) -> dict:
    """Not guarded by an active run: a run reads its config when it starts, and a live one is
    told what changed.
    """
    info = routine_info(request, slug)
    updates = patch_updates(patch)
    # for `outcome`, an explicit null is the one spelling of "clear it"
    if "outcome" in patch.model_fields_set and patch.outcome is None:
        updates["outcome"] = None
    return apply_updates(request.app, info, updates)


def _apply_tuning_alone(app: FastAPI, info: registry.RoutineInfo, tuning: dict) -> dict:
    """A patch of tuning keys only, which leaves routine.yaml untouched."""
    repaired = apply_tuning(info.cfg.dir, tuning)
    commit_config(app.state.server, info.cfg.dir,
                  f"tuning.yaml edit via web ({', '.join(tuning)})")
    app.state.scheduler.rescan()
    told = signal_config_change(info, list(tuning), dict(tuning))
    return _landed(list(tuning), told=told, repaired=repaired)


def _landed(updated: list[str], *, told: bool, repaired: list[str]) -> dict:
    return {"ok": True, "updated": updated,
            **({"told_live_run": True} if told else {}),
            **({"repaired": repaired} if repaired else {})}


def apply_updates(app: FastAPI, info: registry.RoutineInfo, updates: dict, *,
                  message: str = "") -> dict:
    """Apply already-validated RoutinePatch fields, all or nothing.

    `updated` names every field the patch carried, captured before the appliers pop them: the
    Decisions page checks its patch against that list, so a dropped key must be missing from it.
    `repaired` names stale keys a merged block held in the file and lost in this write.
    """
    server = app.state.server
    raw = read_yaml(info.cfg.dir / "routine.yaml", {})
    requested = list(updates)
    signal_values = dict(updates)
    # Tuning is the recipe's, not the user's sealed config: it lands in tuning.yaml, and is
    # judged here but written only once every other field has passed.
    tuning = {k: updates.pop(k) for k in TUNING_KEYS if updates.get(k) is not None}
    if tuning:
        validate_tuning(tuning)
        if not updates:
            return _apply_tuning_alone(app, info, tuning)
    repaired: list[str] = []
    _apply_grants(raw, updates)
    _apply_permissions(server, info, raw, updates)
    _apply_library_references(server, raw, updates)
    if "run_gate" in updates:
        repaired += apply_run_gate(raw, updates)
    _apply_resources(raw, updates)
    if "ladder" in updates:
        repaired += apply_ladder(raw, updates)
    if "tags" in updates:
        raw["tags"] = clean_tags(updates.pop("tags"))
    if "triggers_remove" in updates:
        raw["triggers"] = without_triggers(raw.get("triggers"), updates.pop("triggers_remove"))
    _apply_rules(server, info, raw, updates)
    # Last: it files a health event for each model role the patch drops, which a later refusal
    # would make untrue.
    apply_bindings(server, raw, updates, slug=info.slug)
    for key, val in updates.items():
        if isinstance(val, dict) and isinstance(raw.get(key), dict):
            raw[key].update(val)
        else:
            raw[key] = val
    if tuning:
        repaired += apply_tuning(info.cfg.dir, tuning)
    told = write_routine_config(
        app, info, raw,
        message=message or f"routine.yaml edit via web ({', '.join(requested)})",
        fields=requested, values=signal_values)
    return _landed(requested, told=told, repaired=repaired)
