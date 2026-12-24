"""The filing check's VALUE half — a `config_patch` field whose value the apply would refuse or
silently drop. (`config_bridge.py` judges a patch's KEYS and composes both halves.)

The standing limit on every check: NEVER STRICTER THAN THE APPLY — refusing a proposal the click
would have taken loses a change invisibly. So each check asks the function or model the apply
itself uses, a value needing state the asking run cannot reach (a model's context-window fit)
stays with the click, and `null` keeps meaning "clear it". Each returns the refusal the asking
run reads on the filing turn, or "".
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from rsched.config import schedule
from rsched.config.base import DECISION_ROLES, UNCENSORED_OFF
from rsched.config.outcome import MAX_MEASURES, OutcomeConfig
from rsched.config.routine import load_routine
from rsched.config.server import ServerConfig
from rsched.library import reads
from rsched.permissions.capabilities import (
    DEFAULT_KIND_SOURCE,
    SETTING_DEFAULTS,
    capabilities_for,
    floor_capabilities,
)
from rsched.permissions.declarations import library_requires
from rsched.permissions.entities import normalize_grants

from .configflow import MODEL_ROW_KEY, SERVER_KEY
from .patchmodels import ConversationPatch, RoutinePatch, SchedulePatch


def _why(exc: ValidationError) -> str:
    """A pydantic ValidationError as one operator-readable clause per bad field."""
    return "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'value'}: "
                     f"{e['msg'].removeprefix('Value error, ')}" for e in exc.errors())


def outcome_value(patch: dict | None) -> str:
    """Refuse an `outcome` the apply would refuse (shape per `config/outcome.py`). `null`
    (clear) always passes.
    """
    if not patch or patch.get("outcome") is None:
        return ""
    try:
        OutcomeConfig.model_validate(patch["outcome"])
    except ValidationError as exc:
        return (f"config_patch outcome: {_why(exc)}. An outcome contract is "
                '{"outcome": {"principal": "<who the results are for>", "measures": '
                '[{"id": "<key scripts/outcome.py prints>", "label": "<what a person reads>", '
                '"kind": "count|level", "better": "higher|lower"}, …]}} with at most '
                f'{MAX_MEASURES} measures; {{"outcome": null}} clears one.')
    return ""


@dataclass(frozen=True)
class _Resolved:
    """The apply's own two-layer resolve of a `capabilities` patch, dry-run against the live
    file of the routine it is for.
    """

    name: str               # that routine's slug
    stored: dict            # the capabilities mapping its file holds now
    active: list[str]       # the permission docs it would hold after the patch
    requires: dict          # library permission slug → its `requires:`
    written: dict           # the mapping the apply would write: raised, then floored


def _resolve_capabilities(ctx: Any, patch: dict, target: str) -> _Resolved | None:
    """The dry run both capability checks read, or None when the target has no loadable
    config. The mapping is raised to every held doc's requires and floored back to them, over
    the docs the patch names — or, naming none, the ones the routine holds.
    """
    rdir = Path(ctx.server.routines_home) / target if target else ctx.root_routine_dir
    cfg, _ = load_routine(rdir)
    if cfg is None:
        return None
    docs = patch.get("permissions")
    if not isinstance(docs, list):
        docs = list(cfg.permissions or [])
    available = set(reads.doc_slugs(ctx.server.permissions_home))
    active = [p for p in docs if isinstance(p, str) and p in available]
    lib = library_requires(ctx.server.permissions_home)
    written = floor_capabilities(
        active, lib, capabilities_for(active, lib, dict(patch["capabilities"])))
    return _Resolved(target or rdir.name, cfg.capabilities or {}, active, lib, written)


def capability_value(ctx: Any, patch: dict | None, target: str = "") -> str:
    """Refuse a `capabilities` value the apply would silently FLOOR AWAY while reporting
    success: a gated action survives only while some HELD permission's `requires:` names it, so
    a patch naming only `capabilities` cannot grant one the routine's docs do not cover. A
    patch that also carries the covering `permissions` passes.
    """
    if not patch or not isinstance(patch.get("capabilities"), dict):
        return ""
    found = _resolve_capabilities(ctx, patch, target)
    if found is None:
        return ""
    asked, active, lib = patch["capabilities"], found.active, found.requires
    for key in ("actions", "utils"):
        survived = set(found.written.get(key) or [])
        for name in asked.get(key) or []:
            if not isinstance(name, str) or name in survived:
                continue
            carriers = sorted(s for s, req in lib.items() if name in (req.get(key) or []))
            doc = DEFAULT_KIND_SOURCE.get(name) if key == "actions" else None
            if doc and doc not in carriers:
                carriers.append(doc)
            which = " or ".join(repr(c) for c in carriers) or "no library permission"
            return (f"config_patch capabilities.{key}: {name!r} would be floored away — a "
                    f"gated capability survives only while a HELD permission requires it, and "
                    f"{found.name!r} holds {active or 'none'}. The apply would "
                    f"report success and write the mapping without it. Carry the covering "
                    "permission in the same patch: "
                    f'{{"permissions": {[*active, carriers[0]] if carriers else active}, '
                    f'"capabilities": …}} — {which} requires {name!r}.')
    return ""


def capability_removal(ctx: Any, patch: dict | None, target: str = "") -> str:
    """Refuse a `capabilities` patch whose apply would not do what it reads as. Two ways a
    mapping-only patch misleads, both silent at the click:

    * a capability it DROPS comes straight back, because the apply raises the mapping to every
      held permission's `requires:` — the fix is dropping the permission;
    * a SETTING it omits is reset, because `capabilities` replaces wholesale and an omitted
      dial reads as its all-off value — a change the patch does not name.
    """
    if not patch or not isinstance(patch.get("capabilities"), dict):
        return ""
    found = _resolve_capabilities(ctx, patch, target)
    if found is None:
        return ""
    name, asked, current = found.name, patch["capabilities"], found.stored
    active, lib = found.active, found.requires
    for key in ("actions", "utils"):
        dropped = set(current.get(key) or []) - set(asked.get(key) or [])
        for cap in sorted(dropped & set(found.written.get(key) or [])):
            holders = [d for d in active if cap in ((lib.get(d) or {}).get(key) or [])]
            kept = [d for d in active if d not in holders]
            return (f"config_patch capabilities.{key}: dropping {cap!r} does nothing — "
                    f"{name!r} holds {' and '.join(map(repr, holders))}, which requires it, "
                    "and the apply raises the mapping back to every held permission's "
                    "requires. Drop the PERMISSION instead, and leave `capabilities` out so "
                    f'every setting stays as it is: {{"permissions": {kept}}}.')
    for key, off in SETTING_DEFAULTS.items():
        was = current.get(key)
        if key not in asked and was not in (None, off):
            return (f"config_patch capabilities: it omits {key!r}, which {name!r} has at "
                    f"{was!r} — `capabilities` replaces the mapping WHOLE, so the apply "
                    f"would reset it to {off!r}, a change this card does not name. Carry "
                    f'"{key}": {was!r} in the mapping (or name {off!r} if the reset is '
                    "the point), or patch `permissions` alone and leave `capabilities` out.")
    return ""


def schedule_value(patch: dict | None) -> str:
    """Refuse a `schedule` the apply would refuse, naming the cadence vocabulary — the one
    thing a writer cannot guess. `null` (leave the schedule alone) passes.

    The same two judgements the apply makes: `SchedulePatch` types the field and
    `friendly_to_cron` translates it.
    """
    if not patch or patch.get("schedule") is None:
        return ""
    value = patch["schedule"]
    why = ""
    # The TRANSLATOR first, though the apply types the field first: the refusal set is the same
    # either way, and this order names the CADENCE rather than a key that is only stray because
    # the cadence is unknown.
    if isinstance(value, dict) and isinstance(value.get("friendly"), dict):
        try:
            schedule.friendly_to_cron(value["friendly"])
        except (ValueError, TypeError) as exc:   # a field of the wrong type refuses here too
            why = str(exc)
    if not why:
        try:
            SchedulePatch.model_validate(value)
        except ValidationError as exc:
            why = _why(exc)
    if not why:
        return ""
    cadences = ", ".join(sorted(schedule.SPEC_KEYS))
    return (f"config_patch schedule: {why}. The apply would refuse the whole patch and the user "
            f"would be left with a decision he can read and not take. A schedule is "
            '{"schedule": {"friendly": {"frequency": "<cadence>", …}}} — cadences: '
            f"{cadences} — or a five-field cron as "
            '{"schedule": {"cron": "0 3 * * 1", "tz": "Europe/Berlin"}}. Each cadence reads '
            "only its own keys (`hourly`: minute · `daily`: time · `weekly`: time + weekdays, a "
            "LIST of 0-6 with 0=Sunday · `monthly`: time + day), and switching a routine off is "
            'the top-level `enabled`, not a schedule key.')


def grant_value(patch: dict | None) -> str:
    """Refuse a `grants` row that cannot be stored (`entities.normalize_grants`, the function
    the apply wraps): a TRUE row is legal only for `secret:*` — every other class's
    allow-forever lives in its own routine.yaml key.
    """
    if not patch or patch.get("grants") is None:
        return ""
    _rows, problems = normalize_grants(patch["grants"])
    if not problems:
        return ""
    return (f"config_patch grants: {'; '.join(problems)}. The apply would refuse the whole patch "
            f"and the user would be left with a decision he can read and not take. `grants` "
            'takes entity id → bool ({"secret:FAU_USER": true}), and a TRUE row only for '
            "`secret:*`; a DENIAL (`false`) is legal for any class. To give a routine a util or "
            'an action, carry the permission that requires it: {"permissions": [...], '
            '"capabilities": {"utils": [...]}}.')


def role_value(server: ServerConfig, patch: dict | None) -> str:
    """Refuse a `models` role value this instance cannot serve — `config_fields.validate_models`
    mirrored and no stricter: the DECISION roles are judged against `server.decision_models`,
    a blank role clears to the instance default, and the model's WINDOW fit stays with the click.
    """
    if not patch:
        return ""
    roles = patch.get("models")
    if not isinstance(roles, dict):
        return ""
    for role, name in sorted(roles.items()):
        if name in ("", None) or (role == "uncensored" and name == UNCENSORED_OFF):
            continue
        decision = role in DECISION_ROLES
        catalog = server.decision_models if decision else server.models
        if isinstance(name, str) and name in catalog:
            continue
        which = "decision model (Settings → Decision endpoints)" if decision else "catalog model"
        known = ", ".join(sorted(catalog)) or "none configured"
        return (f"config_patch models.{role}: {name!r} is not a {which} this instance serves — "
                f"the apply would refuse the whole patch and the user would be left with a "
                f"decision he can read and not take. `list_models` names the catalog; here: "
                f"{known}. A blank value clears the role to the instance default.")
    return ""


def machine_value(server: ServerConfig, patch: dict | None) -> str:
    """Refuse a `machines` entry the catalog does not hold — the apply's own test
    (`config_fields.validate_machines`).
    """
    names = (patch or {}).get("machines")
    if not isinstance(names, list):
        return ""
    if unknown := sorted(n for n in names if isinstance(n, str) and n not in server.machines):
        known = ", ".join(sorted(server.machines)) or "none configured"
        return (f"config_patch machines: {', '.join(repr(n) for n in unknown)} "
                f"{'is' if len(unknown) == 1 else 'are'} not a machine this instance has — the "
                f"apply would refuse the whole patch. Machines here: {known}; a new one is "
                "added in Settings → Machines before a routine can be bound to it.")
    return ""


def model_value(patch: dict | None, *, conversation: bool = False) -> str:
    """Refuse a body the apply route's own request model would refuse — the last check,
    catching every field type the named checks do not read (`permissions` as a mapping, a
    string where a list belongs). The server and model-row surfaces have their own shape checks
    and never pass through a routine-shaped model.
    """
    if not patch or SERVER_KEY in patch or MODEL_ROW_KEY in patch:
        return ""
    model = ConversationPatch if conversation else RoutinePatch
    try:
        model.model_validate(patch)
    except ValidationError as exc:
        return (f"config_patch {_why(exc)} — the apply would refuse the whole patch and the "
                "user would be left with a decision he can read and not take.")
    return ""
