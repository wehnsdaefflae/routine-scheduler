"""The accept route's OWN validators, as the settings judge (`settings/validate.py`) calls them.

Two tables, read as DATA by the judge and by tests/test_recommend_coverage.py: `semantic_checks`
(field → the accept's meaning check, raising the way the accept raises) and `whole_field_checks`
(field → a check that answers for the whole field, for the two the patch model cannot carry).
Each entry is the SAME function the accept runs — never a second copy of a rule — so a value the
judge passes is a value the accept takes, and the judge is never stricter than the accept.
"""

from __future__ import annotations

from collections.abc import Callable

from . import fields


def semantic_checks(server: object | None = None) -> dict[str, Callable[[object], object]]:
    """Governable field → the accept route's OWN semantic validator for it, bound to `server`
    and raising `HTTPException` when the accept would refuse the value.

    THE COVERED SET, AS DATA: `_semantic_problem` dispatches on this table and
    tests/test_recommend_coverage.py reads its keys, so what is checked is read from the code
    that does the checking. A hand-kept second list of "the fields we check" would agree with
    itself while the coverage drifted — which is the defect this table exists to stop (R2884).
    Called with no server it still names its keys.
    """
    from rsched.permissions import rootgrants

    from . import config_fields, patch_merge

    return {
        "connections": lambda value: config_fields.validate_connections(
            value if isinstance(value, dict) else {}),
        "efforts": lambda value: config_fields.validate_efforts(
            value if isinstance(value, dict) else {}),
        "machines": lambda value: config_fields.validate_machines(
            server, value if isinstance(value, list) else []),
        "models": lambda value: config_fields.validate_models(
            server, value if isinstance(value, dict) else {}),
        # The grant edges' own judgement, called pure (`rootgrants`): absolute after `~`/$VAR
        # expansion, never a credential store. No `current` — a proposal is a NEW grant, so it
        # never re-asserts a store the loader is asking the operator to narrow.
        "fs_read_roots": lambda value: rootgrants.normalize_roots("fs_read_roots", value),
        "fs_write_roots": lambda value: rootgrants.normalize_roots("fs_write_roots", value),
        "grants": _grants_problem,
        "capabilities": _capabilities_problem,
        # The tuning knobs: `patch_merge.validate_tuning` is the accept's floor, field by field.
        "deliberation": lambda value: patch_merge.validate_tuning({"deliberation": value}),
        "ladder_turn_interval": lambda value: patch_merge.validate_tuning(
            {"ladder_turn_interval": value}),
        "oversight_turns": lambda value: patch_merge.validate_tuning({"oversight_turns": value}),
        "keep_runs": patch_merge.validate_keep_runs,
        # Judged over the DEFAULT block, as the loader reads a stored one: every rule it applies
        # (a known key, a bool `enabled`, a `rung_height` of at least 1) holds of a stored block
        # already, so the merge cannot make a sound proposal unsound.
        "ladder": lambda value: patch_merge.apply_ladder({}, {"ladder": value}),
        "run_gate": _run_gate_problem,
        "reminders": lambda value: patch_merge.validate_shared_reminders(
            server, [str(r) for r in value] if isinstance(value, list) else []),
        "rules": lambda value: _rules_problem(server, value),
        "schedule": _schedule_problem,
    }


def _run_gate_problem(value: object) -> None:
    """The accept's own model (`RunGateConfig`, the merge validator) over the proposal ALONE.

    The one rule that depends on the stored block — an enabled gate needs a check — is judged
    only when the proposal names `checks` itself (it REPLACES the stored list, so the proposal
    is the whole answer); otherwise the stored list decides and the rule is not applied here.
    """
    from fastapi import HTTPException

    from rsched.config.routine import RunGateConfig

    if not isinstance(value, dict):
        return    # the shape check already refuses a non-mapping
    probe = dict(value) if "checks" in value else {**value, "enabled": False}
    try:
        RunGateConfig.model_validate(probe)
    except ValueError as exc:
        raise HTTPException(422, f"run_gate: {exc}") from exc


def _rules_problem(server: object, value: object) -> None:
    """`rules.apply_changes`' own reading: every slug must name a rule the library holds."""
    from fastapi import HTTPException

    from rsched.library import rules

    slugs = [str(r) for r in value] if isinstance(value, list) else []
    if missing := rules.unknown(server.rules_home, slugs):  # type: ignore[attr-defined]
        raise HTTPException(400, f"unknown rule: {missing[0]!r}")


def _schedule_problem(value: object) -> None:
    """The accept's translation of the friendly cadence (`patch_merge.friendly_cron`),
    on the spec `fields.patch_shape` hands it — a `disabled` cadence carries no spec at all.
    """
    key, shaped = fields.patch_shape("schedule", value, lane_managed=False)
    if key == "schedule" and isinstance(shaped, dict):
        from . import patch_merge

        patch_merge.friendly_cron(shaped["friendly"])


def _capabilities_problem(value: object) -> None:
    """The accept route's own judgement of a capabilities mapping, raised the way it raises.

    `grants.normalize_capabilities` is the function `write_permission_layers` wraps, and the
    accept 422s on its problems — an unknown key, a non-list `actions`/`utils`, or a dial value
    off its ladder. The patch model only checks `dict`, so a value could be filed, offered and
    then refused on the click; and because the accept is WHOLE-DRAFT, that one field takes every
    other change the person kept down with it.

    No stricter than the accept, by construction: the same function over the same mapping. The
    RAISE/FLOOR step against the held permissions is NOT re-run here — it needs the library and
    the routine's current docs, and a floored-away capability is a different finding
    (`config_bridge.capability_value`) from a value that cannot be stored at all.
    """
    from fastapi import HTTPException

    from rsched.permissions.grants import normalize_capabilities

    if value is not None and not isinstance(value, dict):
        raise HTTPException(422, "capabilities: must be a mapping")
    _, problems = normalize_capabilities(value if isinstance(value, dict) else {})
    if problems:
        raise HTTPException(422, "; ".join(problems))


def _grants_problem(value: object) -> None:
    """The accept route's own judgement of the grant-decision rows, raised the way it raises.

    A grant row is an ENTITY ID → bool (`secret:FAU_USER: true`), and the one thing a writer
    reaches for instead is a plural BUCKET NAME holding bare names — `{"secrets": ["FAU_USER"]}`
    — which `RoutinePatch` takes as "a dict" and the accept then 400s. Because the accept is
    whole-draft, that one row discarded every other change in the same draft: a routine created
    with a secret named in its `setup` kept its pattern's DEFAULT cadence, with its proposed
    schedule, permissions and rules sitting unapplied behind the row nobody could edit out.

    So the judge asks `entities.normalize_grants` — the function `api_routine_patch` wraps —
    and the value is dropped at the WRITER with the sentence the person would have read on
    their click. `drafts.read` judges a stored document through this same path, so a draft
    written before this check is readable and acceptable: the one bad row falls away and the
    changes beside it survive.
    """
    from fastapi import HTTPException

    from rsched.permissions.entities import normalize_grants

    _gmap, problems = normalize_grants(value or {})
    if problems:
        raise HTTPException(400, "; ".join(problems))


def whole_field_checks() -> dict[str, Callable[[object], str]]:
    """Governable field → a check that answers for the WHOLE field, INSTEAD of the shape-then-
    meaning pair the other fields go through — also part of the covered set, read from code.
    Each returns the refusal sentence, or "" when the value stands.

    Neither of these is a `RoutinePatch` field: the accept routes `finish_line` to
    `runs/finishline.py` and `triggers` to `api_hooks.reconciled_triggers`, so the patch model
    would refuse every value either one can hold — including the `triggers: []` and empty finish
    line every shipped pattern carries. Their own owners are the only judges that apply.
    """
    return {"finish_line": _finish_line_problem, "triggers": _triggers_problem}


def _finish_line_problem(value: object) -> str:
    """The finish line's own owner judging it (`runs/finishline.py`), which is also what the
    settings page's PUT uses — so both doors refuse the same documents.
    """
    from rsched.runs import finishline

    if value is not None and not isinstance(value, dict):
        return ('finish_line: a finish line is {"outcomes": [{"text", "judge", "date"}], '
                '"until": "YYYY-MM-DD"} — not a ' + type(value).__name__)
    raw = value if isinstance(value, dict) else {}
    try:
        norm = finishline.normalize(raw)
    except (ValueError, TypeError, AttributeError) as exc:
        return f"finish_line: {exc}"
    if found := finishline.problems(norm):
        return "finish_line: " + "; ".join(str(f) for f in found)
    strays = [o for o in (raw.get("outcomes") or [])
              if not (isinstance(o, dict) and o.get("judge") in finishline.JUDGES)]
    if strays:
        return (f"finish_line: every outcome names its judge — one of "
                f"{', '.join(finishline.JUDGES)}")
    return ""


def _triggers_problem(value: object) -> str:
    """The trigger list's own owner judging it: `reconciled_triggers` against an EMPTY current
    list, which is the hardest reading — every row in the value has to be creatable. It writes
    nothing (identity is minted in memory and thrown away), which is why it can be asked here.
    """
    from fastapi import HTTPException

    from rsched.web.api_hooks import reconciled_triggers

    if value is not None and not isinstance(value, (list, tuple)):
        return "triggers: a trigger list is a list of {type, cooldown_s}"
    try:
        reconciled_triggers([], list(value or []))
    except HTTPException as exc:
        return str(exc.detail)
    except (ValueError, TypeError, KeyError) as exc:
        return f"triggers: {exc}"
    return ""
