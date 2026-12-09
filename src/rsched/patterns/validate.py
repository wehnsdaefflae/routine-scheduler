"""The settings VOCABULARY JUDGE — would the page's own accept take this value, and if not, why?

ONE judge, reached by every WRITER of a proposed setting (F610). The recommender validated what
the system model proposed and nothing else did, so the other writers — "follow this pattern",
the pattern-diff half of "Recommend for this routine", a pattern stored in the library — put
values into a routine's pending changes that the accept route refuses, and the refusal arrived
on the operator's click. The accept is whole-draft, so one refused field 400s every other change
the person kept: that is how `connections: {"fau-mail": {"scopes": [...]}}` — a util's name where
an OAuth provider belongs — cost ewsan-bohrdaten-steward all nine of its proposed settings, and
how `budgets: {"max_minutes": 900}` (a budget this repo has never had) cost four clicks and a
hand-typed toast.

The check belongs to the writer, not to each caller: `drafts.write` and `store.create` call
`problems()` here, so a call site added later is validated by construction rather than by
whoever remembers. `problem()` returns the SENTENCE the writer refuses with — it names the
offending key and the vocabulary that was allowed instead, because a refusal that teaches
nothing is a defect in this project.

How a field is judged, in the order tried:

* not a setting, or not governable — the vocabulary itself is wrong; `fields` is the list.
* a field with an owner of its own (`_WHOLE`): `triggers` and `finish_line` are not fields of
  `RoutinePatch` at all (the accept routes them to `api_hooks.reconciled_triggers` and
  `engine/finishline.py`), so judging them by the patch model would refuse every value —
  including the `triggers: []` and empty `finish_line` that all 12 SHIPPED patterns carry. A
  guard that blocks the operator is worse than the defect it closes.
* everything else: SHAPE by `RoutinePatch`, then MEANING by the accept route's own validators
  (`semantic_checks`). `NO_SEMANTIC_CHECK` names every governable field the accept route
  judges by shape alone, with the reason it needs nothing more. A semantic check is the
  accept's own validator raising `HTTPException` — or, where that validator wraps a pure
  function (`rootgrants.normalize_roots` for the folder grants), that function itself, raising
  its own `ValueError` subclass: the SAME rule either way, never a second copy.

A value needing instance state — a catalog model name, a machine — is judged only when a
`server` is passed (`NEEDS_CATALOGS`); without one its semantic half is SKIPPED rather than
guessed, because a missing catalog is not evidence the value is bad, and a filing check stricter
than the accept would refuse a proposal that works.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from . import fields

log = logging.getLogger("rsched.patterns.validate")

#: The two checks that read an instance CATALOG. Without a server their semantic half is
#: skipped rather than guessed — a missing catalog is not evidence the value is bad.
NEEDS_CATALOGS = frozenset({"machines", "models", "reminders", "rules"})

#: Every governable field with NO semantic check in `semantic_checks()` /
#: `whole_field_checks()`, and why it needs none: the accept route judges it by the patch
#: model's shape alone. The `runrecord.BEHAVIOUR` / `NOT_BEHAVIOUR` idiom: each
#: `fields.GOVERNABLE` key is in exactly one of the three, so a new governable field forces a
#: choice (tests/test_recommend_coverage.py fails on one in none of them). A field the accept
#: judges by MEANING never belongs here — the accept is whole-draft, so one such value offered
#: unjudged takes every other kept change down with it (R2884, closed by D335). The set is a
#: shrink-only RATCHET.
NO_SEMANTIC_CHECK: dict[str, str] = {
    "budgets": "`BudgetsPatch`/`_check_budgets` is the whole check — a name `DEFAULT_BUDGETS` "
               "knows, an integer (-1 = unlimited); the accept adds nothing beyond it",
    "improve": "a bare bool on `RoutinePatch`, written by the generic merge; no meaning to judge",
    "permissions": "the accept never refuses one: unknown doc slugs are silently DROPPED "
                   "(`resolve_permission_layers`), and 'a list of strings' is the patch model's "
                   "own check. A proposal can land PARTIALLY — that is R2314's other half, and "
                   "a loudness problem (the dropped-proposal increment), not a validity one",
    "tags": "`clean_tags` strips and drops blanks and raises nothing — unrefusable by design",
}


def valid(key: str, value: object, server: object | None = None) -> bool:
    """Would the page's own accept take this value? `problem()` says why not."""
    return not problem(key, value, server)


def problem(key: str, value: object, server: object | None = None) -> str:
    """"" when the accept would take `key: value`, else the sentence a writer refuses with —
    the offending key, what is wrong with it, and the vocabulary that was allowed instead.
    """
    if key not in fields.BY_KEY:
        return (f"{key!r} is not a setting — a proposal may carry "
                f"{', '.join(fields.GOVERNABLE)}.")
    if not fields.BY_KEY[key].governable:
        return (f"{key}: a proposal never carries a routine's own {key} — it is what makes one "
                f"routine this routine. A proposal may carry "
                f"{', '.join(fields.GOVERNABLE)}.")
    if whole := whole_field_checks().get(key):
        return whole(value)
    return _shape_problem(key, value) or _semantic_problem(key, value, server)


def problems(settings: object, server: object | None = None) -> list[str]:
    """Every reason this settings mapping could not be proposed as it stands, one sentence per
    offending field. Empty when every value would survive the accept.

    Takes `object`, not `dict`: the callers hand over a document read from a library YAML file
    or a proposal built by a model, so "not a mapping at all" is one of the answers this has to
    be able to give rather than a shape it may assume.
    """
    if not isinstance(settings, dict):
        return ["settings is a mapping of field → value"]
    return [why for key in sorted(settings)
            if (why := problem(key, settings[key], server))]


def _shape_problem(key: str, value: object) -> str:
    """Why `RoutinePatch` — the one validated writer of a routine's config — would refuse this
    value's SHAPE, named in the settings vocabulary the person reads rather than the patch's.
    """
    from pydantic import ValidationError

    from ..web.api_routine_patch import RoutinePatch

    try:
        pkey, pvalue = fields.patch_shape(key, value, lane_managed=False)
    except (ValueError, TypeError, AttributeError) as exc:
        return f"{key}: {exc}"
    try:
        RoutinePatch.model_validate({pkey: pvalue})
    except ValidationError as exc:
        return "; ".join(_rows(key, exc)) or f"{key}: the settings patch model refuses it"
    except (ValueError, TypeError) as exc:
        return f"{key}: {exc}"
    return ""


def _rows(key: str, exc) -> list[str]:
    """One readable sentence per pydantic error, led by the SETTINGS key — `budgets` rather
    than the patch spelling, and `reminders` rather than `shared_reminders`.
    """
    out = []
    for e in exc.errors():
        loc = [str(p) for p in (e.get("loc") or [])][1:]
        msg = str(e.get("msg") or "").removeprefix("Value error, ")
        out.append(f"{key}.{'.'.join(loc)}: {msg}" if loc else f"{key}: {msg}")
    return out


def semantic_checks(server: object | None = None) -> dict[str, Callable[[object], object]]:
    """Governable field → the accept route's OWN semantic validator for it, bound to `server`
    and raising `HTTPException` when the accept would refuse the value.

    THE COVERED SET, AS DATA: `_semantic_problem` dispatches on this table and
    tests/test_recommend_coverage.py reads its keys, so what is checked is read from the code
    that does the checking. A hand-kept second list of "the fields we check" would agree with
    itself while the coverage drifted — which is the defect this table exists to stop (R2884).
    Called with no server it still names its keys.
    """
    from .. import rootgrants
    from ..web import api_routine_patch, config_fields, patch_merge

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
        # never re-asserts a store the loader is asking the operator to narrow. Before 0.562.0
        # a creation draft proposing `fs_write_roots: ["work"]` passed here and 400d on the
        # accept, taking every other kept change with it.
        "fs_read_roots": lambda value: rootgrants.normalize_roots("fs_read_roots", value),
        "fs_write_roots": lambda value: rootgrants.normalize_roots("fs_write_roots", value),
        "grants": _grants_problem,
        "capabilities": _capabilities_problem,
        # The tuning knobs: `patch_merge.validate_tuning` is the accept's floor, field by field.
        "deliberation": lambda value: patch_merge.validate_tuning({"deliberation": value}),
        "ladder_turn_interval": lambda value: patch_merge.validate_tuning(
            {"ladder_turn_interval": value}),
        "oversight_turns": lambda value: patch_merge.validate_tuning({"oversight_turns": value}),
        "keep_runs": api_routine_patch.validate_keep_runs,
        # Judged over the DEFAULT block, as the loader reads a stored one: every rule it applies
        # (a known key, a bool `enabled`, a `rung_height` of at least 1) holds of a stored block
        # already, so the merge cannot make a sound proposal unsound.
        "ladder": lambda value: patch_merge.apply_ladder({}, {"ladder": value}),
        "run_gate": _run_gate_problem,
        "reminders": lambda value: api_routine_patch.validate_shared_reminders(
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

    from ..config.routine import RunGateConfig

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

    from .. import rules

    slugs = [str(r) for r in value] if isinstance(value, list) else []
    if missing := rules.unknown(server.rules_home, slugs):  # type: ignore[attr-defined]
        raise HTTPException(400, f"unknown rule: {missing[0]!r}")


def _schedule_problem(value: object) -> None:
    """The accept's translation of the friendly cadence (`api_routine_patch.friendly_cron`),
    on the spec `fields.patch_shape` hands it — a `disabled` cadence carries no spec at all.
    """
    key, shaped = fields.patch_shape("schedule", value, lane_managed=False)
    if key == "schedule" and isinstance(shaped, dict):
        from ..web import api_routine_patch

        api_routine_patch.friendly_cron(shaped["friendly"])


def _capabilities_problem(value: object) -> None:
    """The accept route's own judgement of a capabilities mapping, raised the way it raises.

    `grants.normalize_capabilities` is the function `write_permission_layers` wraps, and the
    accept 422s on its problems — an unknown key, a non-list `actions`/`utils`, or a dial value
    off its ladder. The patch model only checks `dict`, so a value could be filed, offered and
    then refused on the click; and because the accept is WHOLE-DRAFT, that one field takes every
    other change the person kept down with it.

    Measured: a creation draft proposed `capabilities.jobs: "all"` — `all` is the `runs` dial's
    vocabulary, the job layer's is off/on — and the operator met "capabilities.jobs must be off
    or on" when he accepted the new routine's proposed settings, with nothing in the draft
    naming which of its seven fields was at fault.

    No stricter than the accept, by construction: the same function over the same mapping. The
    RAISE/FLOOR step against the held permissions is NOT re-run here — it needs the library and
    the routine's current docs, and a floored-away capability is a different finding
    (`config_bridge.capability_value`) from a value that cannot be stored at all.
    """
    from fastapi import HTTPException

    from ..grants import normalize_capabilities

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

    from ..entities import normalize_grants

    _gmap, problems = normalize_grants(value or {})
    if problems:
        raise HTTPException(400, "; ".join(problems))


def whole_field_checks() -> dict[str, Callable[[object], str]]:
    """Governable field → a check that answers for the WHOLE field, INSTEAD of the shape-then-
    meaning pair the other fields go through — also part of the covered set, read from code.
    Each returns the refusal sentence, or "" when the value stands.

    Neither of these is a `RoutinePatch` field: the accept routes `finish_line` to
    `engine/finishline.py` and `triggers` to `api_hooks.reconciled_triggers`, so the patch model
    would refuse every value either one can hold — including the `triggers: []` and empty finish
    line every shipped pattern carries. Their own owners are the only judges that apply.
    """
    return {"finish_line": _finish_line_problem, "triggers": _triggers_problem}


def _finish_line_problem(value: object) -> str:
    """The finish line's own owner judging it (`engine/finishline.py`), which is also what the
    settings page's PUT uses — so both doors refuse the same documents.
    """
    from ..engine import finishline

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

    from ..web.api_hooks import reconciled_triggers

    if value is not None and not isinstance(value, (list, tuple)):
        return "triggers: a trigger list is a list of {type, cooldown_s}"
    try:
        reconciled_triggers([], list(value or []))
    except HTTPException as exc:
        return str(exc.detail)
    except (ValueError, TypeError, KeyError) as exc:
        return f"triggers: {exc}"
    return ""


def _semantic_problem(key: str, value: object, server: object | None) -> str:
    """Why the accept route's own validator would refuse this shaped-correct value, or "".

    Dispatches on `semantic_checks()`; a field that table does not name is not checked here,
    and `NO_SEMANTIC_CHECK` holds the decision taken for each one. A validator that cannot RUN
    is not evidence the value is bad — it is logged and the value stands, because a check
    stricter than the accept would refuse a proposal that works.
    """
    from fastapi import HTTPException

    from ..rootgrants import RootGrantError

    try:
        check = semantic_checks(server).get(key)
        if check is None or (server is None and key in NEEDS_CATALOGS):
            return ""
        check(value)
    except HTTPException as exc:
        return str(exc.detail)
    except RootGrantError as exc:
        return str(exc)
    except Exception:
        log.warning("validate: could not semantically check %s", key, exc_info=True)
    return ""
