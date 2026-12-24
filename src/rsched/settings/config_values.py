"""The filing check's VALUE half — a `config_patch` field whose value the apply would refuse.

`config_bridge.py` judges a patch's KEYS: which surface it is for, which fields that surface
has, which inner keys each mapping field takes. This module judges the VALUES of the fields
whose value can be judged without the web layer: a patch whose keys are all real otherwise
reaches the Decisions page with an apply button that cannot work.

The standing limit on every check here: **never stricter than the apply** — refusing a proposal
the click would have taken loses a change invisibly. So a value needing server state the engine
cannot reach (a model's context-window fit, `web/model_fit.model_window_problem`) stays with the
click, and `null` keeps meaning "clear it" exactly as `api_routine_patch` reads it.
"""

from __future__ import annotations


def _why(exc) -> str:
    """A pydantic ValidationError as one operator-readable clause per bad field."""
    return "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'value'}: "
                     f"{e['msg'].removeprefix('Value error, ')}" for e in exc.errors())


def outcome_value(patch: dict | None) -> str:
    """Refuse an `outcome` VALUE the apply would refuse (shape per `config/outcome.py`).

    `config_bridge.patch_nested` does not look inside `outcome`, so without this an unfileable
    contract (e.g. over `outcome.MAX_MEASURES`) reaches the click. `null` (clear) always passes.
    """
    if not patch or patch.get("outcome") is None:
        return ""
    from pydantic import ValidationError

    from rsched.config.outcome import MAX_MEASURES, OutcomeConfig

    try:
        OutcomeConfig.model_validate(patch["outcome"])
    except ValidationError as exc:
        return (f"config_patch outcome: {_why(exc)}. An outcome contract is "
                '{"outcome": {"principal": "<who the results are for>", "measures": '
                '[{"id": "<key scripts/outcome.py prints>", "label": "<what a person reads>", '
                '"kind": "count|level", "better": "higher|lower"}, …]}} with at most '
                f'{MAX_MEASURES} measures; {{"outcome": null}} clears one.')
    return ""


def capability_value(ctx, patch: dict | None, target: str = "") -> str:
    """Refuse a `capabilities` VALUE the apply would silently FLOOR AWAY — the apply reports
    success and writes the mapping without it.

    The apply (`api_routine_patch._apply_permissions_fields` → `write_permission_layers`)
    floors the mapping to the held docs' requires (D8): a gated action survives only while some
    HELD permission's `requires:` names it, so a patch naming only `capabilities` cannot grant
    one the routine's docs do not cover.

    No stricter than the apply, by construction: the floor compared against IS the apply's own
    (`floor_capabilities` over `capabilities_for`) over the same doc set. A patch
    that also carries the covering `permissions` passes.
    """
    if not patch or not isinstance(patch.get("capabilities"), dict):
        return ""
    from pathlib import Path

    from rsched.config.routine import load_routine
    from rsched.library import library_reads
    from rsched.permissions.capabilities import (
        DEFAULT_KIND_SOURCE,
        capabilities_for,
        floor_capabilities,
    )

    home = Path(ctx.server.routines_home)
    rdir = home / target if target else ctx.root_routine_dir
    cfg, _ = load_routine(rdir)
    if cfg is None:
        return ""
    want_docs = patch.get("permissions")
    if not isinstance(want_docs, list):
        want_docs = list(cfg.permissions or [])
    available = set(library_reads.doc_slugs(ctx.server.permissions_home))
    active = [p for p in want_docs if isinstance(p, str) and p in available]
    lib = library_reads.requires(ctx.server.permissions_home)
    asked = patch["capabilities"]
    kept = floor_capabilities(active, lib, capabilities_for(active, lib, dict(asked)))
    for key in ("actions", "utils"):
        survived = set(kept.get(key) or [])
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
                    f"{(target or rdir.name)!r} holds {active or 'none'}. The apply would "
                    f"report success and write the mapping without it. Carry the covering "
                    "permission in the same patch: "
                    f'{{"permissions": {[*active, carriers[0]] if carriers else active}, '
                    f'"capabilities": …}} — {which} requires {name!r}.')
    return ""


def capability_removal(ctx, patch: dict | None, target: str = "") -> str:
    """Refuse a `capabilities` patch whose apply would not do what it reads as — the DRY RUN of
    the apply's own two-layer resolve (`api_routine_edit.resolve_permission_layers`) against the
    target's live file.

    Two ways a mapping-only patch misleads, both silent at the click:

    * a capability it DROPS comes straight back: the apply raises the mapping to every HELD
      permission's `requires:`, so removing a gated action while keeping the permission that
      requires it removes nothing. The fix is dropping the permission, which names no mapping.
    * a SETTING it omits is reset: `capabilities` replaces wholesale and an omitted dial reads
      as its all-off value (`capabilities.SETTING_DEFAULTS`). A reset the patch does not name is a
      change nobody proposed, so it is refused; naming the default makes it a proposal.

    The refusal returns to the asking run on the same turn with the exact fix, so no change is
    lost — the case `capability_value` already refuses in the other direction.
    """
    if not patch or not isinstance(patch.get("capabilities"), dict):
        return ""
    from pathlib import Path

    from rsched.config.routine import load_routine
    from rsched.library import library_reads
    from rsched.permissions.capabilities import (
        SETTING_DEFAULTS,
        capabilities_for,
        floor_capabilities,
    )

    rdir = Path(ctx.server.routines_home) / target if target else ctx.root_routine_dir
    cfg, _ = load_routine(rdir)
    if cfg is None:
        return ""
    name, asked, current = target or rdir.name, patch["capabilities"], cfg.capabilities or {}
    docs = patch.get("permissions")
    docs = list(cfg.permissions or []) if not isinstance(docs, list) else docs
    available = set(library_reads.doc_slugs(ctx.server.permissions_home))
    active = [p for p in docs if isinstance(p, str) and p in available]
    lib = library_reads.requires(ctx.server.permissions_home)
    after = floor_capabilities(active, lib, capabilities_for(active, lib, dict(asked)))
    for key in ("actions", "utils"):
        dropped = set(current.get(key) or []) - set(asked.get(key) or [])
        for cap in sorted(dropped & set(after.get(key) or [])):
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
    """Refuse a `schedule` VALUE the apply would refuse (`patch_nested` never looks inside).

    A card proposing `{"friendly": {"frequency": "every_n_minutes"}}` filed clean, reached the
    Decisions page and answered the click `invalid schedule: unknown frequency
    'every_n_minutes'`. The cadence vocabulary is the one thing a writer cannot guess, so the
    refusal names it.

    No stricter than the apply, by construction: `SchedulePatch` is the model
    `api_routine_patch` types the field with, and `friendly_to_cron` is the function
    `patch_merge.friendly_cron` wraps — the same two judgements, in the same order. `null`
    (leave the schedule alone) passes, and a `disabled` cadence carries no spec at all.
    """
    if not patch or patch.get("schedule") is None:
        return ""
    from pydantic import ValidationError

    from rsched.config import schedule

    from .schedule_spec import SchedulePatch

    value = patch["schedule"]
    why = ""
    # The TRANSLATOR first, though the apply types the field before calling it: the refusal set
    # is the same either way (the apply runs both), and this is the order that names the CADENCE
    # rather than a stray key that is only stray because the cadence is unknown — `every_n_minutes`
    # with its `minutes` read as "`minutes` is not a key of `manual`".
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
    """Refuse a `grants` VALUE the apply would refuse — an entity-id row that cannot be stored.

    `{"grants": {"util:browser-session": true, "util:mail:send": true}}` filed clean and the
    click answered `a true row is only valid for secret:*`. A TRUE row is
    legal only for `secret:*`; every other class's allow-forever lives in its native
    routine.yaml key, so a util a routine should hold is a PERMISSION that requires it, carried
    in the same patch — the shape `capability_value` already teaches.

    No stricter than the apply, by construction: `entities.normalize_grants` is the function
    `api_routine_patch` wraps, and it 400s on exactly these problems. `settings/acceptchecks.py`
    judges the settings accept's `grants` through the same function; this is the config_patch
    door, which had no value check at all.
    """
    if not patch or patch.get("grants") is None:
        return ""
    from rsched.permissions.entities import normalize_grants

    _rows, problems = normalize_grants(patch["grants"])
    if not problems:
        return ""
    return (f"config_patch grants: {'; '.join(problems)}. The apply would refuse the whole patch "
            f"and the user would be left with a decision he can read and not take. `grants` "
            'takes entity id → bool ({"secret:FAU_USER": true}), and a TRUE row only for '
            "`secret:*`; a DENIAL (`false`) is legal for any class. To give a routine a util or "
            'an action, carry the permission that requires it: {"permissions": [...], '
            '"capabilities": {"utils": [...]}}.')


def role_value(server, patch: dict | None) -> str:
    """Refuse a `models` role VALUE this instance cannot serve (`patch_nested` judges only
    the role NAMES).

    Mirrors `web/config_fields.validate_models` and is deliberately no stricter:

    - the DECISION roles are judged against `server.decision_models`, not the chat catalog —
      which is why `rolecatalog.roles_problem` (chat catalog for every role) is not reused.
    - blanking a role (`""`/`null`) clears it to the instance default, so it passes.
    - the model's WINDOW fit stays with the click (`web/model_fit.model_window_problem`).
    """
    if not patch:
        return ""
    roles = patch.get("models")
    if not isinstance(roles, dict):
        return ""
    from rsched.config.base import DECISION_ROLES, UNCENSORED_OFF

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


def machine_value(server, patch: dict | None) -> str:
    """Refuse a `machines` entry the catalog does not hold — the apply's own test
    (`web/config_fields.validate_machines`), which 400s on exactly this.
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
    """Refuse a body the apply route's own MODEL would refuse — the last check, catching every
    field type the named checks above do not read (`permissions` as a mapping, a string where
    a list belongs).

    No stricter than the apply, by construction: `RoutinePatch` / `ConversationPatch` ARE the
    request models the two PATCH routes type their body with. The instance surface is
    `server_shape`'s and one catalog row is `model_row_shape`'s, so neither passes through the
    routine-shaped model here — each is judged by the route that will apply it.
    """
    from .configflow import MODEL_ROW_KEY, SERVER_KEY

    if not patch or SERVER_KEY in patch or MODEL_ROW_KEY in patch:
        return ""
    from pydantic import ValidationError

    from rsched.web.conversations.api_conversation_config import ConversationPatch
    from rsched.web.routines.api_routine_patch import RoutinePatch

    model = ConversationPatch if conversation else RoutinePatch
    try:
        model.model_validate(patch)
    except ValidationError as exc:
        return (f"config_patch {_why(exc)} — the apply would refuse the whole patch and the "
                "user would be left with a decision he can read and not take.")
    return ""
