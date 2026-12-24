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
  `runs/finishline.py`), so judging them by the patch model would refuse every value —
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

from . import fields
from .acceptchecks import semantic_checks, whole_field_checks

log = logging.getLogger("rsched.settings.validate")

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

    from rsched.web.routines.api_routine_patch import RoutinePatch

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


def _semantic_problem(key: str, value: object, server: object | None) -> str:
    """Why the accept route's own validator would refuse this shaped-correct value, or "".

    Dispatches on `semantic_checks()`; a field that table does not name is not checked here,
    and `NO_SEMANTIC_CHECK` holds the decision taken for each one. A validator that cannot RUN
    is not evidence the value is bad — it is logged and the value stands, because a check
    stricter than the accept would refuse a proposal that works.
    """
    from fastapi import HTTPException

    from rsched.permissions.rootgrants import RootGrantError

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
