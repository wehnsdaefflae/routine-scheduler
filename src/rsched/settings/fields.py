"""The settings VOCABULARY — every value on a routine page that a pattern may carry, in one
canonical, comparable form.

Three readers need the same answer to "is this routine's value the pattern's value?": the page
(which marks an override), the recommender (which proposes only real differences) and the
"Save as new pattern" button (enabled only when the routine matches no pattern at all). One
canonical form per field is what keeps them agreeing — a list of rules is a SET, so `[a, b]` and
`[b, a]` are the same value; a trigger's id and webhook token are identity, not configuration,
so two routines with a webhook trigger each hold the same value.

A field is `governable` when a pattern may carry it; `name` and `description` are never — they
are what makes one routine this routine. `ask_first` fields are never applied without the
person's click, even at creation: a pattern pre-deciding which shared secrets a routine may
receive would be a pattern granting secrets.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from rsched.config.base import DEFAULT_BUDGETS, DEFAULT_LADDER, DEFAULT_TURN_INTERVAL


@dataclass(frozen=True)
class Field:
    key: str
    group: str
    label: str
    shape: str          # "set" | "map" | "scalar" | "doc"
    governable: bool = True
    ask_first: bool = False


FIELDS: tuple[Field, ...] = (
    Field("schedule", "schedule", "Schedule", "doc"),
    Field("run_gate", "schedule", "Run gate", "doc"),
    Field("triggers", "schedule", "Triggers", "doc"),
    Field("improve", "schedule", "Include in improvement", "scalar"),
    # D203: the operator's own per-routine switch, deliberately NOT governable — a pattern
    # that reasserted it would write an explicit value into every follower's config, which
    # is how 28 routines sat on a superseded default (R2782).
    Field("chain_actions", "schedule", "Action chaining", "scalar", governable=False),
    Field("permissions", "abilities", "Permissions", "set"),
    Field("capabilities", "abilities", "Capabilities", "doc"),
    Field("rules", "abilities", "General rules", "set"),
    Field("reminders", "abilities", "Shared reminders", "set"),
    Field("grants", "access", "Secret exposure & declined access", "map", ask_first=True),
    Field("finish_line", "goal", "Finish line", "doc"),
    Field("budgets", "limits", "Budgets", "map"),
    Field("keep_runs", "limits", "Retention", "scalar"),
    Field("fs_read_roots", "reach", "Read-only roots", "set"),
    Field("fs_write_roots", "reach", "Read-write roots", "set"),
    Field("connections", "reach", "Connections", "map"),
    Field("machines", "reach", "Machines", "set"),
    # Like chain_actions, the operator's own switch: a pattern must not turn a safety check off.
    Field("root_check", "reach", "Root command check", "scalar", governable=False),
    Field("models", "models", "Models", "map"),
    Field("efforts", "models", "Reasoning effort", "map"),
    Field("deliberation", "models", "Deliberation", "scalar"),
    # The escalation ladder, split by authority class (docs/architecture.md): `ladder` is CONFIG
    # (whether runs of this routine are supervised at all, and the ladder's height in rungs —
    # the recursion limit), the two TURN knobs are TUNING. A pattern may carry all three — a
    # family of routines that should be supervised is exactly the kind of thing a pattern says.
    Field("ladder", "limits", "Oversight", "map"),
    Field("ladder_turn_interval", "models", "Turn interval", "scalar"),
    Field("oversight_turns", "models", "Rung budget", "scalar"),
    Field("tags", "identity", "Tags", "set"),
    Field("name", "identity", "Name", "scalar", governable=False),
    Field("description", "identity", "Description", "scalar", governable=False),
)
BY_KEY = {f.key: f for f in FIELDS}
GOVERNABLE = tuple(f.key for f in FIELDS if f.governable)

#: A trigger's identity and its secret are not configuration: two routines each holding a webhook
#: trigger hold the same setting, whatever their ids and whatever their webhook tokens.
_TRIGGER_IDENTITY = ("id", "token", "created")


def canonical(key: str, value: object) -> object:
    """The comparable form of one field's value. Unknown keys raise — a field that is not in
    the vocabulary is a field no pattern can govern and no page can mark.
    """
    f = BY_KEY[key]
    if value is None:
        return {"set": [], "map": {}}.get(f.shape)
    if f.shape == "set":
        return sorted({str(v) for v in value}) if isinstance(value, (list, tuple, set)) else []
    if key == "capabilities":
        from rsched.permissions.capabilities import effective_settings

        # what the mapping MEANS, setting by setting: a setting it leaves out holds its
        # all-off value (`effective_capabilities` explains why) — so a pattern written before
        # a setting existed still compares equal to a routine that never touched it
        caps = value if isinstance(value, dict) else {}
        caps = {**caps, **effective_settings(caps)}
        return {k: (sorted({str(x) for x in v}) if isinstance(v, (list, tuple, set)) else v)
                for k, v in sorted(caps.items()) if v not in (None, [], "")}
    if key == "triggers":
        from rsched.scheduling.triggers import with_defaults

        # defaults spelled out: routine.yaml leaves them out, the validated config names them
        rows = [{k: v for k, v in sorted(with_defaults(t).items()) if k not in _TRIGGER_IDENTITY}
                for t in (value if isinstance(value, list) else []) if isinstance(t, dict)]
        return sorted(rows, key=lambda r: json.dumps(r, sort_keys=True))
    if key == "finish_line":
        return _canonical_finish_line(value if isinstance(value, dict) else {})
    if f.shape in ("map", "doc"):
        return json.loads(json.dumps(value, sort_keys=True, default=str))
    return value


def _canonical_finish_line(doc: dict) -> dict:
    """What the operator set — never what the runs reported about it (distances, evidence)."""
    from rsched.runs.finishline import ENGINE_OWNED, assign_ids, normalize

    norm = normalize(doc)
    assign_ids(norm["outcomes"])
    return {"outcomes": [{k: v for k, v in sorted(o.items()) if k not in ENGINE_OWNED}
                         for o in norm["outcomes"]],
            "until": norm["until"]}


def equal(key: str, a: object, b: object) -> bool:
    return json.dumps(canonical(key, a), sort_keys=True) == json.dumps(canonical(key, b),
                                                                       sort_keys=True)


def diff(before: dict, after: dict, keys: list[str] | None = None) -> dict[str, dict]:
    """Field → `{before, after}` (plus `added`/`removed` for a set) for every key whose value
    differs. `keys` limits the comparison — a pattern compares only what it governs.
    """
    out: dict[str, dict] = {}
    for key in keys if keys is not None else [f.key for f in FIELDS]:
        a, b = before.get(key), after.get(key)
        if equal(key, a, b):
            continue
        row: dict = {"before": canonical(key, a), "after": canonical(key, b)}
        if BY_KEY[key].shape == "set":
            row["added"] = sorted(set(row["after"]) - set(row["before"]))
            row["removed"] = sorted(set(row["before"]) - set(row["after"]))
        out[key] = row
    return out


def overrides(settings: dict, pattern_settings: dict) -> list[str]:
    """The governed fields where this routine departs from its pattern."""
    return sorted(diff(settings, pattern_settings, [k for k in pattern_settings
                                                    if k in BY_KEY]))


def matches(settings: dict, pattern_settings: dict) -> bool:
    return not overrides(settings, pattern_settings)


def snapshot(cfg) -> dict:
    """One routine's settings as a canonical document — what its page shows, what a pattern
    is compared against, and what "Save as new pattern" copies into the library.
    """
    from rsched.config.schedule import cron_to_friendly
    from rsched.runs import finishline

    friendly = cron_to_friendly(cfg.cron) if cfg.enabled else {"frequency": "disabled"}
    values = {
        "schedule": {"friendly": friendly},
        "run_gate": cfg.run_gate.model_dump(),
        "triggers": list(cfg.triggers or []),
        "improve": bool(cfg.improve),
        "chain_actions": bool(cfg.chain_actions),
        "permissions": list(cfg.permissions or []),
        "capabilities": effective_capabilities(cfg.capabilities),
        "rules": list(cfg.rules or []),
        "reminders": list(cfg.shared_reminders or []),
        "grants": dict(cfg.grants or {}),
        "finish_line": finishline.load(Path(cfg.dir)),
        "budgets": {**DEFAULT_BUDGETS, **(cfg.budgets or {})},
        "keep_runs": int(cfg.keep_runs),
        "fs_read_roots": [tilde(p) for p in cfg.fs_read_roots],
        "fs_write_roots": [tilde(p) for p in cfg.fs_write_roots],
        "connections": dict(cfg.connections or {}),
        "machines": list(cfg.machines or []),
        "root_check": cfg.root_check,
        "models": dict(cfg.models or {}),
        "efforts": dict(cfg.efforts or {}),
        "deliberation": cfg.deliberation,
        # The ladder's config block, defaults filled in so a routine that never mentioned it
        # compares equal to one that wrote the defaults out (the same reason budgets does it).
        "ladder": {**DEFAULT_LADDER, **(cfg.ladder or {})},
        # The two TURN knobs read from TUNING, not routine.yaml. `oversight_turns` stays
        # None when unset: None means DERIVED (n // 2 + 1, floored), and filling in the derived
        # number here would make a routine that leaves it to the engine compare unequal to one
        # that pinned the same value by hand — two different settings.
        "ladder_turn_interval": int(cfg.tuning.get("ladder_turn_interval")
                                    or DEFAULT_TURN_INTERVAL),
        "oversight_turns": cfg.tuning.get("oversight_turns"),
        "tags": list(cfg.tags or []),
        "name": cfg.name,
        "description": cfg.description,
    }
    return {k: canonical(k, v) for k, v in values.items()}


def effective_capabilities(caps: object) -> dict:
    """A capabilities mapping with every setting present — what the routine's file MEANS.

    A file that leaves a setting out holds what the run reads for it, so comparing the raw
    mappings would call two routines with the same effective settings different and mark an
    override nobody chose. The settings are read through `capabilities.effective_settings`, the
    reading the run policy uses — never a second copy of it.
    """
    from rsched.permissions.capabilities import effective_settings

    raw = dict(caps) if isinstance(caps, dict) else {}
    return {"actions": list(raw.get("actions") or []), "utils": list(raw.get("utils") or []),
            **effective_settings(raw)}


def patch_shape(key: str, value: object, lane_managed: bool) -> tuple[str, object]:
    """One settings value in the shape the validated routine PATCH takes.

    The schedule's "disabled" cadence is the routine's off switch, so it lands on `enabled`
    — keeping the cron it had, ready for the day it is switched back on. A lane-managed
    routine's own cadence decides nothing (the lane fires it), so all its schedule value can
    still say is that it is on.
    """
    if key == "schedule":
        spec = dict(value) if isinstance(value, dict) else {}
        friendly = spec.get("friendly") or {"frequency": "manual"}
        if friendly.get("frequency") == "disabled":
            return "enabled", False
        if lane_managed:
            return "enabled", True
        return "schedule", {"friendly": friendly}
    if key == "reminders":
        return "shared_reminders", value
    return key, value


def tilde(path: object) -> str:
    """$HOME → ~, so a root written into settings — a routine's at creation, a pattern saved
    from one — never embeds the account's home path. Only $HOME itself or a path under it:
    a sibling that merely shares its prefix (`/home/me-data` beside `/home/me`) is kept.
    """
    home, text = str(Path.home()), str(path)
    return "~" + text[len(home):] if text == home or text.startswith(home + "/") else text
