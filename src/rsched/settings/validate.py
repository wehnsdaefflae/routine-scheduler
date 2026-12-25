"""The settings JUDGE — would the settings accept take this value, and if not, why?

Every WRITER of a proposed setting asks here (`drafts.write`, the pattern store, the
recommender): the accept is whole-draft, so one refused field takes every other change down
with it, and a bad value must be refused where it is written. A field with an owner of its own
is judged by that owner (`whole_field_checks`); every other by SHAPE through `RoutinePatch` and
by MEANING through the accept's own validator (`semantic_checks`) — each check IS the function
the accept runs, so the judge is never stricter than the accept.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import cast

from fastapi import HTTPException
from pydantic import ValidationError

from rsched.config.rungate import RunGateConfig
from rsched.config.server import ServerConfig
from rsched.library import rules
from rsched.permissions import fsroots
from rsched.permissions.capabilities import normalize_capabilities
from rsched.permissions.entities import normalize_grants
from rsched.runs import finishline

from . import config_fields, fields, patch_merge
from .patchmodels import RoutinePatch

log = logging.getLogger("rsched.settings.validate")

#: The checks that read an instance CATALOG. Without a server their semantic half is skipped
#: rather than guessed — a missing catalog is not evidence the value is bad.
NEEDS_CATALOGS = frozenset({"machines", "models", "reminders", "rules"})

#: Every governable field with NO check in `semantic_checks()` / `whole_field_checks()`, and
#: why it needs none. Each `fields.GOVERNABLE` key is in exactly one of the three, so a new
#: governable field forces a choice (tests/settings/test_recommend_coverage.py); a field the accept
#: judges by MEANING never belongs here. A shrink-only ratchet.
NO_SEMANTIC_CHECK: dict[str, str] = {
    "budgets": "`BudgetsPatch`/`_check_budgets` is the whole check — a name `DEFAULT_BUDGETS` "
               "knows, an integer (-1 = unlimited); the accept adds nothing beyond it",
    "improve": "a bare bool on `RoutinePatch`, written by the generic merge; no meaning to judge",
    "permissions": "the accept never refuses one: unknown doc slugs are silently DROPPED "
                   "(`resolve_permission_layers`), and 'a list of strings' is the patch model's "
                   "own check. A proposal can land PARTIALLY — a loudness problem, not a "
                   "validity one",
    "tags": "`clean_tags` strips and drops blanks and raises nothing — unrefusable by design",
}


def valid(key: str, value: object, server: ServerConfig | None = None) -> bool:
    """Would the page's own accept take this value? `problem()` says why not."""
    return not problem(key, value, server)


def problem(key: str, value: object, server: ServerConfig | None = None) -> str:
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


def problems(settings: object, server: ServerConfig | None = None) -> list[str]:
    """Every reason this settings mapping could not be proposed as it stands, one sentence per
    offending field; empty when every value would survive the accept. Takes `object`: the
    document comes from a library file or a model, so "not a mapping" is one of the answers.
    """
    if not isinstance(settings, dict):
        return ["settings is a mapping of field → value"]
    return [why for key in sorted(settings)
            if (why := problem(key, settings[key], server))]


def _shape_problem(key: str, value: object) -> str:
    """Why `RoutinePatch` would refuse this value's SHAPE, named in the settings vocabulary the
    person reads rather than the patch's.
    """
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


def _rows(key: str, exc: ValidationError) -> list[str]:
    """One readable sentence per pydantic error, led by the SETTINGS key — `reminders` rather
    than the patch's `shared_reminders`.
    """
    out = []
    for e in exc.errors():
        loc = [str(p) for p in (e.get("loc") or [])][1:]
        msg = str(e.get("msg") or "").removeprefix("Value error, ")
        out.append(f"{key}.{'.'.join(loc)}: {msg}" if loc else f"{key}: {msg}")
    return out


def _semantic_problem(key: str, value: object, server: ServerConfig | None) -> str:
    """Why the accept's own validator would refuse this correctly shaped value, or "".

    A field `semantic_checks()` does not name is not checked. A validator that cannot RUN is
    not evidence the value is bad: it is logged and the value stands.
    """
    try:
        check = semantic_checks(server).get(key)
        if check is None or (server is None and key in NEEDS_CATALOGS):
            return ""
        check(value)
    except HTTPException as exc:
        return str(exc.detail)
    except fsroots.RootGrantError as exc:
        return str(exc)
    except Exception:
        log.warning("validate: could not semantically check %s", key, exc_info=True)
    return ""


def semantic_checks(server: ServerConfig | None = None) -> dict[str, Callable[[object], object]]:
    """Governable field → the accept's OWN meaning check for it, bound to `server` and raising
    as the accept raises (`HTTPException`, or `RootGrantError` for the folder grants).

    This table IS the covered set: `_semantic_problem` dispatches on it and the coverage test
    reads its keys, so what is checked is read from the code that checks. Called with no server
    it still names its keys.
    """
    # A catalog check is only ever CALLED with a server: `_semantic_problem` skips those
    # without one.
    catalogs = cast("ServerConfig", server)
    return {
        "connections": lambda value: config_fields.validate_connections(
            value if isinstance(value, dict) else {}),
        "efforts": lambda value: config_fields.validate_efforts(
            value if isinstance(value, dict) else {}),
        "machines": lambda value: config_fields.validate_machines(
            catalogs, value if isinstance(value, list) else []),
        "models": lambda value: config_fields.validate_models(
            catalogs, value if isinstance(value, dict) else {}),
        # No `current`: a proposal is a NEW grant, so it never re-asserts a credential store
        # the routine already holds.
        "fs_read_roots": lambda value: fsroots.normalize_roots("fs_read_roots", value),
        "fs_write_roots": lambda value: fsroots.normalize_roots("fs_write_roots", value),
        "grants": _grants_problem,
        "capabilities": _capabilities_problem,
        "deliberation": lambda value: patch_merge.validate_tuning({"deliberation": value}),
        "ladder_turn_interval": lambda value: patch_merge.validate_tuning(
            {"ladder_turn_interval": value}),
        "oversight_turns": lambda value: patch_merge.validate_tuning({"oversight_turns": value}),
        "keep_runs": config_fields.validate_keep_runs,
        # Judged over the DEFAULT block, as the loader reads a stored one: every rule it
        # applies holds of a stored block already, so the merge cannot make a sound proposal
        # unsound.
        "ladder": lambda value: patch_merge.apply_ladder({}, {"ladder": value}),
        "run_gate": _run_gate_problem,
        "reminders": lambda value: config_fields.validate_shared_reminders(
            catalogs, [str(r) for r in value] if isinstance(value, list) else []),
        "rules": lambda value: _rules_problem(catalogs, value),
        "schedule": _schedule_problem,
    }


def _run_gate_problem(value: object) -> None:
    """The accept's own model (`RunGateConfig`) over the proposal ALONE.

    The one rule that depends on the stored block — an enabled gate needs a check — is judged
    only when the proposal names `checks` itself (it replaces the stored list, so the proposal
    is the whole answer); otherwise the stored list decides and the rule is not applied here.
    """
    if not isinstance(value, dict):
        return    # the shape check already refuses a non-mapping
    probe = dict(value) if "checks" in value else {**value, "enabled": False}
    try:
        RunGateConfig.model_validate(probe)
    except ValueError as exc:
        raise HTTPException(422, f"run_gate: {exc}") from exc


def _rules_problem(server: ServerConfig, value: object) -> None:
    """Every slug must name a rule the library holds — `rules.apply_changes`' own reading."""
    slugs = [str(r) for r in value] if isinstance(value, list) else []
    if missing := rules.unknown(server.rules_home, slugs):
        raise HTTPException(400, f"unknown rule: {missing[0]!r}")


def _schedule_problem(value: object) -> None:
    """The accept's translation of the friendly cadence, on the spec `fields.patch_shape`
    hands it — a `disabled` cadence carries no spec at all.
    """
    key, shaped = fields.patch_shape("schedule", value, lane_managed=False)
    if key == "schedule" and isinstance(shaped, dict):
        config_fields.friendly_cron(shaped["friendly"])


def _capabilities_problem(value: object) -> None:
    """The accept's own judgement of a capabilities mapping (`normalize_capabilities`): an
    unknown key, a non-list `actions`/`utils`, a dial value off its ladder.

    The raise-and-floor step against the held permissions is not re-run here: it needs the
    library and the routine's docs, and a floored-away capability is a different finding
    (`config_values.capability_value`) from a value that cannot be stored at all.
    """
    if value is not None and not isinstance(value, dict):
        raise HTTPException(422, "capabilities: must be a mapping")
    _, found = normalize_capabilities(value if isinstance(value, dict) else {})
    if found:
        raise HTTPException(422, "; ".join(found))


def _grants_problem(value: object) -> None:
    """The accept's own judgement of the grant-decision rows (`entities.normalize_grants`): a
    row is an ENTITY ID → bool (`secret:FAU_USER: true`), never a plural bucket of bare names
    (`{"secrets": ["FAU_USER"]}`), which the patch model takes as "a dict".
    """
    _, found = normalize_grants(value or {})
    if found:
        raise HTTPException(400, "; ".join(found))


def whole_field_checks() -> dict[str, Callable[[object], str]]:
    """Governable field → a check that answers for the WHOLE field, instead of the
    shape-then-meaning pair — also part of the covered set. Each returns the refusal sentence,
    or "" when the value stands.

    Neither field is a `RoutinePatch` field (the accept routes each to its own owner), so the
    patch model would refuse every value either can hold, the empty one included.
    """
    return {"finish_line": _finish_line_problem, "triggers": _triggers_problem}


def _finish_line_problem(value: object) -> str:
    """The finish line judged by its own owner (`runs/finishline.py`), as the settings page's
    PUT judges it — so both doors refuse the same documents.
    """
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
    """The trigger list judged by `reconciled_triggers` against an EMPTY current list — the
    hardest reading, where every row has to be creatable. It writes nothing: identity is minted
    in memory and thrown away.
    """
    if value is not None and not isinstance(value, (list, tuple)):
        return "triggers: a trigger list is a list of {type, cooldown_s}"
    try:
        patch_merge.reconciled_triggers([], list(value or []))
    except HTTPException as exc:
        return str(exc.detail)
    except (ValueError, TypeError, KeyError) as exc:
        return f"triggers: {exc}"
    return ""
