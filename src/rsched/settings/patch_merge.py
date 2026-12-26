"""What a PATCH's fields BECOME in the stored config: the bindings replaced wholesale, the
partial blocks (`ladder`, `run_gate`) merged over the stored one, the tuning knobs, and the
trigger list reconciled against the one a routine holds.

A partial block is judged on the RESULT of the merge, the only thing that describes what will be
written, against the vocabulary the loader scrubs with. A key the PATCH names outside it is
refused — a typo must be loud — while a stale key only the STORED block carries is dropped and
named (`repaired`), since no patch could otherwise clear it. Everything raises `HTTPException`.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException

from rsched.config.base import (
    DEFAULT_LADDER,
    DELIBERATION_LEVELS,
    LADDER_KEYS,
    MIN_OVERSIGHT_TURNS,
)
from rsched.config.rungate import RunGateConfig
from rsched.config.server import ServerConfig
from rsched.config.tuning import write_tuning
from rsched.health.log import log_health_event
from rsched.scheduling import triggers

from . import fields
from .config_fields import (
    validate_connections,
    validate_efforts,
    validate_machines,
    validate_models,
)

#: `run_gate`'s whole vocabulary, read off the model that validates the merge.
RUN_GATE_KEYS = frozenset(RunGateConfig.model_fields)

#: What the Triggers card can CREATE. Its own name beside `triggers.TRIGGER_TYPES` because
#: the two answer different questions: what a config may NAME and what this card may MINT.
CREATABLE_TRIGGERS = ("webhook",)
_TRIGGER_BOUNDS = ("cooldown_s",)


# -- the bindings: models, efforts, connections, machines ------------------------------------

def cleared_roles(stored: dict | None, incoming: dict | None) -> list[tuple[str, str]]:
    """The (role, model) pairs `incoming` DROPS relative to `stored`: a role that had a model
    and is no longer named, or is named with an empty value. `models` is replaced wholesale, so
    this comparison is the only moment the loss is visible.
    """
    kept = incoming or {}
    return [(role, str(model)) for role, model in (stored or {}).items()
            if model and not kept.get(role)]


def apply_bindings(server: ServerConfig, raw: dict, updates: dict, *, slug: str) -> None:
    """Validate every binding key present in `updates` and write it into `raw`, REPLACING the
    stored value and popping the key. Files `model_role_cleared` for each role the edit drops,
    naming routine `slug` — after validation, so a refused payload cleared nothing.
    """
    if "models" in updates:
        incoming = updates.pop("models")
        dropped = cleared_roles(raw.get("models"), incoming)
        raw["models"] = validate_models(server, incoming, stored=raw.get("models"))
        for role, model in dropped:
            log_health_event(server.routines_home, "model_role_cleared", routine=slug,
                             run_id="", role=role, model=model,
                             detail=f"models.{role} named {model!r} and this edit dropped the "
                                    f"key, so the role resolves to nothing; re-send it with "
                                    f"every role the routine should keep")
    if "efforts" in updates:
        raw["efforts"] = validate_efforts(updates.pop("efforts"))
    if "connections" in updates:
        raw["connections"] = validate_connections(updates.pop("connections"))
    if "machines" in updates:
        raw["machines"] = validate_machines(server, updates.pop("machines"))


# -- the partial blocks: ladder, run_gate -----------------------------------------------------

def merge_block(stored: dict, patch: object, known: frozenset[str],
                label: str) -> tuple[dict, list[str]]:
    """Merge `patch` over `stored`, enforce `known` on the RESULT, and return (result, repaired).

    `repaired` names every stored key dropped as unknown, qualified with `label`
    (`ladder.max_depth`). A key the PATCH names outside `known` is a 400 instead.
    """
    if not isinstance(patch, dict):
        raise HTTPException(400, f"{label}: expected a mapping of {sorted(known)}")
    if unknown := sorted(set(patch) - known):
        raise HTTPException(400, f"{label}: unknown key(s) {unknown} "
                                 f"(expected {sorted(known)})")
    merged = {**stored, **patch}
    repaired = [f"{label}.{key}" for key in sorted(set(merged) - known)]
    return {key: val for key, val in merged.items() if key in known}, repaired


def apply_ladder(raw: dict, updates: dict) -> list[str]:
    """Merge a partial `ladder` block into the stored one, validate the RESULT, pop the key and
    return the keys repaired out of it.

    The stored block is read over the DEFAULTS, as the loader reads it, so one holding nothing
    but a stale key still merges into a complete block. A bad value is refused here rather than
    left to the loader, which degrades an unreadable block toward OFF: a save that answered
    "saved" for `rung_height: 0` would silently disable the ladder.
    """
    block = raw.get("ladder")
    stored = {**DEFAULT_LADDER, **(block if isinstance(block, dict) else {})}
    merged, repaired = merge_block(stored, updates.pop("ladder") or {}, LADDER_KEYS, "ladder")
    if not isinstance(merged.get("enabled"), bool):
        raise HTTPException(400, "ladder.enabled: expected true or false")
    height = merged.get("rung_height")
    if isinstance(height, bool) or not isinstance(height, int) or height < 1:
        raise HTTPException(400, f"ladder.rung_height: expected a whole number of rungs of at "
                                 f"least 1 (got {height!r}) — it is also floored by "
                                 "budgets.max_child_depth at run time")
    raw["ladder"] = merged
    return repaired


def apply_run_gate(raw: dict, updates: dict) -> list[str]:
    """Merge a partial `run_gate` into the stored one, validate the RESULT through
    `RunGateConfig`, pop the key and return the keys repaired out of the stored block.

    `{enabled: true}` is sound over a stored check list and unsound over none, so the body
    alone cannot be judged. `checks` REPLACES the stored list.
    """
    stored = raw.get("run_gate")
    merged, repaired = merge_block(stored if isinstance(stored, dict) else {},
                                   updates.pop("run_gate"), RUN_GATE_KEYS, "run_gate")
    try:
        raw["run_gate"] = RunGateConfig.model_validate(merged).model_dump()
    except ValueError as exc:
        raise HTTPException(422, f"run_gate: {exc}") from exc
    return repaired


# -- the tuning knobs (tuning.yaml) -----------------------------------------------------------

def validate_tuning(tuning: dict) -> None:
    """Judge every tuning field before anything is written: a known deliberation level, and
    both ladder knobs at or above `MIN_OVERSIGHT_TURNS` — the engine's own floor, under which
    an interval is too short to judge and a rung hands back nothing.
    """
    level = tuning.get("deliberation")
    if level is not None and level not in DELIBERATION_LEVELS:
        raise HTTPException(400, f"deliberation: unknown level {level!r} "
                                 f"(expected one of {DELIBERATION_LEVELS})")
    for key in ("ladder_turn_interval", "oversight_turns"):
        val = tuning.get(key)
        if val is None:
            continue
        # `oversight_turns: 0` is the one spelling of "derive it again"; a turn interval of 0
        # is not sound — there is no interval to derive from.
        if key == "oversight_turns" and val == 0:
            continue
        if isinstance(val, bool) or not isinstance(val, int) or val < MIN_OVERSIGHT_TURNS:
            raise HTTPException(400, f"{key}: expected a whole number of turns of at least "
                                     f"{MIN_OVERSIGHT_TURNS} (got {val!r}) — a shorter interval "
                                     "cannot be judged, and a rung given fewer turns than that "
                                     "hands back nothing, which reads as `continue`"
                                     + (" (0 = derive it from the turn interval)"
                                        if key == "oversight_turns" else ""))


def apply_tuning(routine_dir: Path, tuning: dict) -> list[str]:
    """Validate the tuning block, then write it — returning the keys `write_tuning` DROPPED.
    `oversight_turns: 0` is written as a REMOVAL: absence is that knob's derived default.
    """
    validate_tuning(tuning)
    if tuning.get("oversight_turns") == 0:
        tuning["oversight_turns"] = None
    return [f"tuning.{k}" for k in write_tuning(routine_dir, tuning)]


# -- the trigger list -------------------------------------------------------------------------

def reconciled_triggers(current: list[dict], target: object) -> list[dict]:
    """The trigger list that makes `current` (routine.yaml's entries) equal `target` (canonical
    rows: type and bounds, no identity). A trigger already there keeps its id and its webhook
    token, so a URL a third party holds keeps working; a row whose bounds changed is a NEW
    trigger under a new URL.

    Writes nothing: a row that cannot become a trigger is a 422 before anything is stored.
    """
    wanted = fields.canonical("triggers", target)
    want = list(wanted) if isinstance(wanted, list) else []
    kept: list[dict] = []
    for entry in current:
        rows = fields.canonical("triggers", [entry])
        row = rows[0] if isinstance(rows, list) and rows else {}
        if row in want:
            want.remove(row)
            kept.append(entry)
    return kept + [_new_trigger(row) for row in want]


def without_triggers(current: object, ids: list[str]) -> list[dict]:
    """`current` (routine.yaml's `triggers`) less the rows `ids` name — what `triggers_remove`
    lands. It never mints. An id the routine does not hold is a 400 naming the ones it does, so
    a stale proposal can never read as applied.
    """
    rows = [t for t in current if isinstance(t, dict)] if isinstance(current, list) else []
    held = [str(t.get("id")) for t in rows]
    if missing := sorted(set(ids) - set(held)):
        raise HTTPException(400, f"triggers_remove: {', '.join(missing)} is not among this "
                                 f"routine's triggers ({', '.join(held) or 'it holds none'})")
    return [t for t in rows if str(t.get("id")) not in ids]


def _new_trigger(row: dict) -> dict:
    """The trigger a row the accepted list GAINS stands for: its id and token minted here, its
    configuration exactly as the row carries it — a cooldown of `0` is a value, not an absence.
    """
    ttype = row.get("type")
    if ttype not in CREATABLE_TRIGGERS:
        raise HTTPException(422, f"triggers: a {ttype!r} trigger cannot be created — one of "
                                 f"{', '.join(CREATABLE_TRIGGERS)}")
    if stray := sorted(set(row) - {"type", *_TRIGGER_BOUNDS}):
        raise HTTPException(422, f"triggers: a {ttype} trigger has no {', '.join(stray)}")
    for key in _TRIGGER_BOUNDS:
        value = row.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise HTTPException(422, f"triggers: {key} is a whole number, 0 or more "
                                     f"(got {value!r})")
    entry = triggers.new_webhook_trigger()
    entry.update({key: row[key] for key in _TRIGGER_BOUNDS})
    return entry
