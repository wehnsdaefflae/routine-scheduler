"""The CAPABILITY vocabulary — routine.yaml `capabilities:`, the machine-enforced half of the
two-layer permission set — and how a mapping is normalized, raised and floored.

A mapping holds SWITCHES (`actions`: gated action kinds; `utils`: reserved utils, by name or
`name:verb`) and SETTINGS the user chooses per routine (the approval dials, the run-history
depth, the reminder and job layers). A conduct permission doc's `requires:` names the switches
its prose presumes and grants nothing: enforcement reads the routine's own mapping alone, so a
doc held without its capability fails CLOSED.
"""

from __future__ import annotations

from rsched.core.ids import is_slug
from rsched.engine.actions.actionschema import KINDS
from rsched.fleet.jobs import LEVELS as JOB_LEVELS
from rsched.fleet.jobs import normalize_setting as normalize_job_setting

from . import configdial

#: What a capability can switch. Two entries are capability TOKENS, never kinds a model emits:
#: `revise_util` (write_util is one kind, and the engine reads create-or-revise off whether the
#: name exists) and `write_recipe` (a write_file / edit_file the engine judges by its path).
#: `detach` is gated but STRUCTURAL: a root conversation's policy holds it from setup.
GATED_KINDS = ("write_util", "revise_util", "remove_util", "write_rule", "write_recipe",
               "detach", "schedule_run", "shell")
#: What a `capabilities.actions` list may name: a gated kind a config can switch. A kind every
#: routine may use needs no switch, and naming one is config that says nothing.
CAPABILITY_ACTIONS = tuple(k for k in GATED_KINDS if k != "detach")
#: The permission doc that canonically covers each gated kind — what a denial names, and what
#: carries the kind through the floor, when no library doc's `requires:` names it.
DEFAULT_KIND_SOURCE = {"write_util": "util-authoring", "revise_util": "util-authoring",
                       "write_recipe": "recipe-authoring", "remove_util": "util-removal",
                       "write_rule": "rule-authoring", "schedule_run": "scheduling",
                       "shell": "shell"}
#: The approval ladder `confirm` (write_util), `rule_confirm` (write_rule) and `remind_confirm`
#: (a curated reminder) share, least → most permissive: `creations` asks for a NEW one only.
#: Three dials because each blast radius is its own decision.
CONFIRM_LEVELS = ("always", "creations", "never")
#: Dial → the ladder it accepts; `config_confirm` carries its own (`configdial`).
APPROVAL_DIALS = {**dict.fromkeys(("confirm", "rule_confirm", "remind_confirm"), CONFIRM_LEVELS),
                  configdial.DIAL: configdial.LEVELS}
#: Access to previous runs. `last` is every routine's floor, `all` the setting for longitudinal
#: work; `none` exists for child runs only, which read their brief and not the archive.
RUN_HISTORY_LEVELS = ("none", "last", "all")
#: The reminder layer, least → most reach: `none` switches it off; `local` applies the routine's
#: own reminders and every curated one that reaches it, and lets it write its own; `global`
#: also writes the curated store and retires a row in another routine's.
REMINDER_LEVELS = ("none", "local", "global")
#: The SETTINGS of a capabilities mapping, each with its all-off value. A setting is the user's
#: choice per routine, never a permission doc's requirement, and passes the floor untouched: it
#: changes how a routine works, not what it may reach.
SETTING_DEFAULTS = {**dict.fromkeys(APPROVAL_DIALS, "always"), "runs": "none",
                    "reminders": "none", "jobs": "off"}
#: An all-off capabilities mapping — the base for cascades and a child run's default.
EMPTY_CAPABILITIES = {"actions": [], "utils": [], **SETTING_DEFAULTS}

#: The routine's own recipe, writable by its run only under the `write_recipe` capability or in
#: a revise leg; and its config, which no run writes under any grant.
RECIPE_PREFIXES = ("main.md", "stages/", "tuning.yaml")
CONFIG_FILE = "routine.yaml"


def _settings(caps: dict) -> dict:
    return {key: caps.get(key) or default for key, default in SETTING_DEFAULTS.items()}


def effective_settings(caps: dict) -> dict:
    """What a capabilities mapping MEANS for each setting — the one reading the run policy and
    the settings page share. A setting left out is its all-off value, except run history,
    whose floor for a routine is `last`.
    """
    out = _settings(caps)
    out["runs"] = "all" if caps.get("runs") == "all" else "last"
    return out


def split_util_verb(entry: str) -> tuple[str, str]:
    """A `utils` entry as `(name, verb)`: `"signal:read"` → `("signal", "read")`, the util's
    one subcommand; `"signal"` → `("signal", "")`, every verb.
    """
    name, _, verb = str(entry or "").partition(":")
    return name, verb


def is_util_entry(entry: object) -> bool:
    if not isinstance(entry, str):
        return False
    name, verb = split_util_verb(entry)
    return is_slug(name) and (not verb or is_slug(verb))


def normalize_capabilities(raw: object, *, label: str = "capabilities",
                           requires: bool = False) -> tuple[dict, list[str]]:
    """Validate and normalize one capabilities mapping — routine.yaml `capabilities:` or, with
    `requires=True`, a permission doc's `requires:`, which may name SWITCHES only. Returns
    (mapping, problems): an invalid part is dropped and reported, so a bad edit degrades a
    capability instead of failing a run.
    """
    known = (("actions", "utils") if requires
             else ("actions", "utils", *SETTING_DEFAULTS))
    if raw is None:
        return {}, []
    if not isinstance(raw, dict):
        return {}, [f"{label} must be a mapping ({' / '.join(known)})"]
    problems = [f"{label}.{k}: unknown key (expected {' / '.join(known)})"
                + (" — that is a setting the user chooses per routine, not a requirement"
                   if requires and k in SETTING_DEFAULTS else "")
                for k in raw if k not in known]
    out: dict = {}
    for key, valid, kind_label in (("actions", lambda a: a in CAPABILITY_ACTIONS,
                                    "a capability"),
                                   ("utils", is_util_entry,
                                    "a kebab-case util name, optionally :verb-scoped")):
        if key not in raw:
            continue
        vals = raw[key]
        if not isinstance(vals, list):
            problems.append(f"{label}.{key} must be a list")
            continue
        problems += [f"{label}.{key}: {v!r} is not {kind_label}"
                     + (" — every routine may use it" if key == "actions" and v in KINDS
                        and v != "detach" else "")
                     for v in vals if not valid(v)]
        out[key] = list(dict.fromkeys(v for v in vals if valid(v)))  # a switch, named once
    if requires:
        return out, problems
    # every refusal names the value it got, so its reader knows which word was wrong
    for dial, ladder in APPROVAL_DIALS.items():
        if dial in raw:
            if raw[dial] in ladder:
                out[dial] = raw[dial]
            else:
                problems.append(f"{label}.{dial} must be {', '.join(ladder[:-1])} "
                                f"or {ladder[-1]}, not {raw[dial]!r}")
    for key, levels in (("runs", RUN_HISTORY_LEVELS), ("reminders", REMINDER_LEVELS)):
        if key in raw and raw[key] in levels:
            out[key] = raw[key]
        elif key in raw:
            problems.append(f"{label}.{key} must be {' or '.join(levels)}, not {raw[key]!r}")
    # the job layer's own module owns its vocabulary and the YAML-boolean reading
    problems += normalize_job_setting(raw, JOB_LEVELS, label, out)
    return out, problems


def capabilities_for(active: list[str], lib: dict[str, dict],
                     base: dict | None = None) -> dict:
    """The activation cascade: RAISE `base` (all-off when None) until every active doc's
    `requires:` in `lib` is covered. The settings are untouched.
    """
    caps = {**EMPTY_CAPABILITIES, **(base or {})}
    actions = list(dict.fromkeys(caps.get("actions") or []))
    utils = list(dict.fromkeys(caps.get("utils") or []))
    for slug in active:
        req = lib.get(slug) or {}
        actions += [a for a in req.get("actions") or [] if a not in actions]
        utils += [u for u in req.get("utils") or [] if u not in utils]
    return {**_settings(caps), "actions": actions, "utils": utils}


def floor_capabilities(active: list[str], lib: dict[str, dict], caps: dict) -> dict:
    """The FLOOR: a gated action or reserved util survives only when a HELD permission's
    `requires:` names it. The settings pass through untouched.

    Raise then floor, and the switches are exactly the union of the active docs' requires —
    no orphan capability can contradict the held permissions.
    """
    caps = {**EMPTY_CAPABILITIES, **(caps or {})}
    req_actions: set[str] = set()
    req_utils: set[str] = set()
    for slug in active:
        req = lib.get(slug) or {}
        req_actions.update(a for a in req.get("actions") or [] if a in GATED_KINDS)
        req_utils.update(req.get("utils") or [])
    active_set = set(active)
    # A gated kind also survives when its canonical source permission is HELD, for a library
    # whose doc does not name the kind yet. The raise has no such fallback: holding the
    # permission adds nothing, only an explicit opt-in is kept.
    actions = list(dict.fromkeys(a for a in caps.get("actions") or []
               if a in req_actions or DEFAULT_KIND_SOURCE.get(a) in active_set))
    # A verb entry is NARROWER than a doc reserving the whole util, so `signal:send` survives
    # under one requiring `signal`. Never the reverse: a doc reserving only `signal:send`
    # cannot float a bare `signal` past the floor.
    req_util_names = {split_util_verb(u)[0] for u in req_utils if not split_util_verb(u)[1]}
    utils = list(dict.fromkeys(u for u in caps.get("utils") or []
             if u in req_utils or split_util_verb(u)[0] in req_util_names))
    return {**_settings(caps), "actions": actions, "utils": utils}
