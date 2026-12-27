"""The settings VOCABULARY — every value on a routine page that a pattern may carry, in one
canonical, comparable form, and both directions between that form and a routine's files:
`snapshot` reads a routine into it, `routine_yaml` writes a pattern's values out of it.

One canonical form per field keeps the page, the recommender and "Save as new pattern" agreeing
on "is this routine's value the pattern's value?": a list of rules is a SET, and a trigger's id
and token are identity, not configuration. A `governable` field is one a pattern may carry; an
`ask_first` field is never applied without the person's click, even at creation.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from rsched.config.base import DEFAULT_BUDGETS, DEFAULT_LADDER, DEFAULT_TURN_INTERVAL
from rsched.config.routine import RoutineConfig
from rsched.config.schedule import cron_to_friendly, friendly_to_cron
from rsched.permissions.capabilities import effective_settings
from rsched.permissions.fsroots import guarded_roots
from rsched.runs import finishline
from rsched.scheduling.triggers import with_defaults


@dataclass(frozen=True)
class Field:
    """One setting: its key, the page group and label it is shown under, and how it compares."""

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
    # The operator's own per-routine switch: a pattern that reasserted it would write an
    # explicit value into every follower's config and pin them to a superseded default.
    Field("chain_actions", "schedule", "Action chaining", "scalar", governable=False),
    Field("permissions", "abilities", "Permissions", "set"),
    Field("capabilities", "abilities", "Capabilities", "doc"),
    Field("rules", "abilities", "General rules", "set"),
    Field("reminders", "abilities", "Shared reminders", "set"),
    # A pattern pre-deciding which shared secrets a routine receives would be a pattern
    # granting secrets, so this one always waits for the click.
    Field("grants", "access", "Secret exposure & declined access", "map", ask_first=True),
    Field("finish_line", "goal", "Finish line", "doc"),
    Field("budgets", "limits", "Budgets", "map"),
    Field("keep_runs", "limits", "Retention", "scalar"),
    Field("fs_read_roots", "reach", "Read-only roots", "set"),
    Field("fs_write_roots", "reach", "Read-write roots", "set"),
    Field("connections", "reach", "Connections", "map"),
    Field("machines", "reach", "Machines", "set"),
    # The operator's own switch too: a pattern must not turn a safety check off.
    Field("root_check", "reach", "Root command check", "scalar", governable=False),
    Field("models", "models", "Models", "map"),
    Field("efforts", "models", "Reasoning effort", "map"),
    # The operator's own switch: a pattern must not lift a check on what a run claims.
    Field("screen_claims", "models", "Claim screen", "scalar", governable=False),
    Field("deliberation", "models", "Deliberation", "scalar"),
    # The escalation ladder: `ladder` is config (whether runs are supervised, and the height in
    # rungs), the two turn knobs are tuning. A pattern may carry all three.
    Field("ladder", "limits", "Oversight", "map"),
    Field("ladder_turn_interval", "models", "Turn interval", "scalar"),
    Field("oversight_turns", "models", "Rung budget", "scalar"),
    Field("tags", "identity", "Tags", "set"),
    # What makes one routine this routine is never a pattern's to carry.
    Field("name", "identity", "Name", "scalar", governable=False),
    Field("description", "identity", "Description", "scalar", governable=False),
)
BY_KEY = {f.key: f for f in FIELDS}
GOVERNABLE = tuple(f.key for f in FIELDS if f.governable)

#: A trigger's identity and its secret are not configuration: two routines each holding a webhook
#: trigger hold the same setting, whatever their ids and whatever their webhook tokens.
_TRIGGER_IDENTITY = ("id", "token", "created")

#: The settings key whose `routine.yaml` key has another name.
_YAML_KEY = {"reminders": "shared_reminders"}
_ROOT_KEYS = ("fs_read_roots", "fs_write_roots")
#: The settings `routine_yaml` copies under their (possibly renamed) key, as they stand.
_COPIED = ("improve", "permissions", "capabilities", "rules", "reminders", "budgets",
           *_ROOT_KEYS, "connections", "machines", "models", "efforts", "tags")


def canonical(key: str, value: object) -> object:
    """The comparable form of one field's value. An unknown key raises `KeyError`: a field
    outside the vocabulary is one no pattern can govern and no page can mark.
    """
    f = BY_KEY[key]
    if value is None:
        return {"set": [], "map": {}}.get(f.shape)
    if f.shape == "set":
        return sorted({str(v) for v in value}) if isinstance(value, (list, tuple, set)) else []
    if key == "capabilities":
        # What the mapping MEANS, setting by setting: one it leaves out holds its all-off
        # value, so a pattern written before a setting existed still compares equal.
        caps = value if isinstance(value, dict) else {}
        caps = {**caps, **effective_settings(caps)}
        return {k: (sorted({str(x) for x in v}) if isinstance(v, (list, tuple, set)) else v)
                for k, v in sorted(caps.items()) if v not in (None, [], "")}
    if key == "triggers":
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
    norm = finishline.normalize(doc)
    finishline.assign_ids(norm["outcomes"])
    return {"outcomes": [{k: v for k, v in sorted(o.items())
                          if k not in finishline.ENGINE_OWNED}
                         for o in norm["outcomes"]],
            "until": norm["until"]}


def equal(key: str, a: object, b: object) -> bool:
    """Whether two values of field `key` are the same setting."""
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
    """Whether the routine holds every value its pattern carries."""
    return not overrides(settings, pattern_settings)


def snapshot(cfg: RoutineConfig) -> dict:
    """One routine's settings as a canonical document — what its page shows, what a pattern
    is compared against, and what "Save as new pattern" copies into the library.
    """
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
        "screen_claims": bool(cfg.screen_claims),
        "deliberation": cfg.deliberation,
        # Defaults filled in, like budgets: a routine that never mentioned the ladder compares
        # equal to one that wrote the defaults out.
        "ladder": {**DEFAULT_LADDER, **(cfg.ladder or {})},
        # `oversight_turns` stays None when unset: None means DERIVED, and filling in the
        # derived number would make a routine that leaves it to the engine compare unequal to
        # one that pinned the same value by hand — two different settings.
        "ladder_turn_interval": int(cfg.tuning.get("ladder_turn_interval")
                                    or DEFAULT_TURN_INTERVAL),
        "oversight_turns": cfg.tuning.get("oversight_turns"),
        "tags": list(cfg.tags or []),
        "name": cfg.name,
        "description": cfg.description,
    }
    return {k: canonical(k, v) for k, v in values.items()}


def effective_capabilities(caps: object) -> dict:
    """A capabilities mapping with every setting present — what the routine's file MEANS, read
    through the same `effective_settings` the run policy uses. Comparing raw mappings would
    mark an override nobody chose wherever a file leaves a setting out.
    """
    raw = dict(caps) if isinstance(caps, dict) else {}
    return {"actions": list(raw.get("actions") or []), "utils": list(raw.get("utils") or []),
            **effective_settings(raw)}


def patch_shape(key: str, value: object, lane_managed: bool) -> tuple[str, object]:
    """One settings value as the `(key, value)` the validated routine PATCH takes.

    The schedule's "disabled" cadence is the routine's off switch, so it lands on `enabled` —
    keeping the cron it had. A lane-managed routine's own cadence decides nothing (the lane
    fires it), so all its schedule value can still say is that it is on.
    """
    if key == "schedule":
        spec = dict(value) if isinstance(value, dict) else {}
        friendly = spec.get("friendly") or {"frequency": "manual"}
        if friendly.get("frequency") == "disabled":
            return "enabled", False
        if lane_managed:
            return "enabled", True
        return "schedule", {"friendly": friendly}
    return _YAML_KEY.get(key, key), value


def routine_yaml(settings: dict, *, tz: str) -> dict:
    """The `routine.yaml` keys a pattern's settings set at creation — the inverse of `snapshot`
    for everything that lives in that file (the finish line and the deliberation level have
    their own: `write_finish_line`, `deliberation`).

    An `ask_first` field is never written here — creation proposes it as a pending change
    instead — and neither is a folder grant naming a credential store, which no pattern may
    carry.
    """
    out: dict = {}
    if "schedule" in settings:
        spec = settings["schedule"] or {}
        friendly = spec.get("friendly") or {"frequency": "manual"}
        out["enabled"] = friendly.get("frequency") != "disabled"
        out["schedule"] = {"cron": friendly_to_cron(friendly), "tz": tz}
    if "run_gate" in settings and (settings["run_gate"] or {}).get("checks"):
        out["run_gate"] = dict(settings["run_gate"])
    for key in _COPIED:
        if key in settings:
            out[_YAML_KEY.get(key, key)] = settings[key]
    for key in _ROOT_KEYS:
        if key in out:
            stores = set(guarded_roots(out[key]))
            out[key] = [root for root in out[key] if str(root) not in stores]
    if "keep_runs" in settings:
        out["retention"] = {"keep_runs": int(settings["keep_runs"])}
    return out


def deliberation(settings: dict) -> str:
    """The deliberation level a pattern's settings carry ("" for none) — a `tuning.yaml` key."""
    return str(settings.get("deliberation") or "")


def write_finish_line(routine_dir: Path, settings: dict, *, now: str) -> None:
    """Save the finish line a pattern's settings carry into its own file; an empty one writes
    nothing.
    """
    doc = settings.get("finish_line")
    if doc and (doc.get("outcomes") or doc.get("until")):
        finishline.save(routine_dir, doc, now=now)


def tilde(path: object) -> str:
    """`$HOME` → `~`, so a root written into settings never embeds the account's home path.
    Only `$HOME` itself or a path under it: a sibling sharing its prefix (`/home/me-data`
    beside `/home/me`) is kept.
    """
    home, text = str(Path.home()), str(path)
    return "~" + text[len(home):] if text == home or text.startswith(home + "/") else text
