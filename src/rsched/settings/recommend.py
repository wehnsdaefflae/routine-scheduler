"""The RECOMMENDER — which pattern fits a routine (`choose`) and what THIS routine needs beyond
it (`recommend`), asked at creation (`at_creation`) and from the routine page.

A recommendation is a proposal, never a write: it becomes pending changes (`drafts.py`) the
person decides with one accept. Nor is it trusted as it arrives — every proposed value goes
through the settings judge (`validate.py`), and one the accept would refuse is dropped rather
than offered. This module only decides WHAT to propose.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from rsched.authoring import suggest
from rsched.config.routine import load_routine
from rsched.config.server import ServerConfig
from rsched.connections.providers import PROVIDERS
from rsched.core.paths import expand
from rsched.library import library_docs
from rsched.library.patterns import store
from rsched.scheduling.gates import checks as gate_checks

from . import drafts, fields, validate

log = logging.getLogger("rsched.settings.recommend")

#: Fields a recommendation may not propose: a trigger's webhook is a token only the server
#: mints; the name and description are the routine's own.
_NOT_PROPOSED = ("triggers", "name", "description")

ROOT_KEYS = ("fs_read_roots", "fs_write_roots")

CHOICE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["pattern", "why"],
    "properties": {"pattern": {"type": "string"}, "why": {"type": "string"}},
}

CHANGES_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["changes"],
    "properties": {"changes": {
        "type": "array",
        "items": {"type": "object", "additionalProperties": False,
                  "required": ["field", "value_json", "reason"],
                  "properties": {
                      "field": {"type": "string"},
                      "value_json": {"type": "string",
                                     "description": "the field's COMPLETE new value as JSON"},
                      "reason": {"type": "string",
                                 "description": "one sentence the person reads beside it"}}},
    }},
}

#: The pattern a routine follows when no pick can be made: one job, no special shape.
NEUTRAL_PATTERN = "one-job"

#: The message the routine page leads a creation draft with.
CHECK_MESSAGE = "check the changes i recommend."

#: How the recommender reads a PERMISSION before proposing it. Each is listed with its
#: `effect:` lines because a summary alone names a topic, and a permission reserving a util
#: VERB pre-approves every such call for good — where without it each call is asked for and
#: approved one at a time, the safer default for an act that speaks as the operator.
PERMISSION_RULE = (
    "PERMISSIONS are listed with what a routine does WITH and WITHOUT each, and WHEN to hold "
    "it. Read both lines before proposing one: propose a permission only when the task needs "
    "something its WITH line adds that its WITHOUT line does not already allow — never for "
    "what the routine can already do without it. A permission marked RESERVES <util:verb> is "
    "a STANDING pre-approval of every such call; without it the run asks for each call and the "
    "person approves that one call. Propose it only when the task says those calls are "
    "pre-approved — the routine's job is to make them unattended — never because the task "
    "might need one now and then.")


def choose(server: ServerConfig, *, workflow: str, name: str, task: str) -> str:
    """The pattern a routine on `workflow` follows: the one built on that workflow when there is
    exactly one, else the system model's pick among all of them. "" only when the library holds
    no pattern at all.
    """
    patterns = store.list_all(Path(server.libraries_home))
    if not patterns:
        return ""
    on_workflow = [p for p in patterns if p["workflow"] == workflow]
    if len(on_workflow) == 1:
        return on_workflow[0]["slug"]
    pool = on_workflow or patterns
    listing = "\n".join(f"- {p['slug']}: {p['summary']} WHEN: {p['when']}" for p in pool)
    obj, _why = suggest._ask_json(server, (
        "Pick the settings pattern this recurring LLM-agent routine should follow. Answer with "
        "one slug from the list.\n\n"
        f"ROUTINE: {name}\nTASK:\n{task[:6000]}\n\nPATTERNS:\n{listing}"),
        CHOICE_SCHEMA, purpose=f"choose pattern → {name}")
    picked = str((obj or {}).get("pattern") or "")
    if any(p["slug"] == picked for p in pool):
        return picked
    # No usable pick (the model is down, or named a slug that is not offered): the NEUTRAL
    # pattern, never whichever sorts first — an alphabetical accident presented as a
    # recommendation.
    if any(p["slug"] == NEUTRAL_PATTERN for p in patterns):
        return NEUTRAL_PATTERN
    return pool[0]["slug"]


def recommend(server: ServerConfig, *, slug: str, saved: dict, pattern: dict | None,
              context: str) -> dict[str, dict]:
    """`{field: {value, reason}}` — what this routine needs that it does not hold now. Empty
    when the system model is unavailable or proposes nothing that validates.
    """
    allowed = [k for k in fields.GOVERNABLE if k not in _NOT_PROPOSED]
    prompt = _prompt(server, slug, saved, pattern, context, allowed)
    obj, why = suggest._ask_json(server, prompt, CHANGES_SCHEMA,
                                 purpose=f"recommend settings → {slug}")
    if obj is None:
        log.warning("recommend(%s): no recommendation (%s)", slug, why)
        return {}
    out: dict[str, dict] = {}
    for row in obj.get("changes") or []:
        key = str(row.get("field") or "")
        if key not in allowed:
            continue
        try:
            value = json.loads(str(row.get("value_json") or "null"))
        except ValueError:
            continue
        if key in ROOT_KEYS:
            value = without_own_dir(value, own_dir(server, slug), saved.get(key))
        if fields.equal(key, saved.get(key), value) or not validate.valid(key, value, server):
            continue
        out[key] = {"value": fields.canonical(key, value),
                    "reason": str(row.get("reason") or "").strip()[:400]}
    return out


def at_creation(server: ServerConfig, *, slug: str, pattern_slug: str, context: str,
                finish_line: dict | None) -> list[str]:
    """After a routine is scaffolded on its pattern: write its pending changes — the finish
    line the person described, the pattern's `ask_first` values (which creation never writes),
    plus whatever the recommender finds — under `CHECK_MESSAGE`. Returns the fields proposed.
    """
    cfg, _problems = load_routine(Path(server.routines_home) / slug)
    if cfg is None:
        return []
    saved = fields.snapshot(cfg)
    pattern = store.read(Path(server.libraries_home), pattern_slug) if pattern_slug else None
    changes = recommend(server, slug=slug, saved=saved, pattern=pattern, context=context)
    if pattern is not None:
        reason = f"the value {pattern['title']} carries — it decides access, so it waits for you"
        changes.update({key: {"value": value, "reason": reason}
                        for key, value in pattern["settings"].items()
                        if fields.BY_KEY[key].ask_first and key not in changes
                        and not fields.equal(key, saved.get(key), value)
                        and validate.valid(key, value, server)})
    if finish_line and (finish_line.get("outcomes") or finish_line.get("until")) \
            and validate.valid("finish_line", finish_line):
        changes["finish_line"] = {"value": fields.canonical("finish_line", finish_line),
                                  "reason": "the finish line you described while designing it"}
    if changes:
        drafts.write(Path(server.routines_home), slug, changes=changes, pattern=None,
                     message=CHECK_MESSAGE, source="creation")
    return sorted(changes)


# -- the prompt -------------------------------------------------------------------------------

def _prompt(server: ServerConfig, slug: str, saved: dict, pattern: dict | None, context: str,
            allowed: list[str]) -> str:
    providers = ", ".join(sorted(PROVIDERS)) or "none configured"
    perms = "\n".join(_permission(d) for d in library_docs.list_docs(server.permissions_home))
    rules = "\n".join(f"- {d['slug']}: {d['summary']}"
                      for d in library_docs.list_docs(server.rules_home))
    # Each gate parameter with its type and meaning: a name alone leaves the model to guess
    # formats, and a `weekdays` check counts from Monday while the SCHEDULE counts from Sunday.
    kinds = "\n".join(
        f"- {kind}: {meaning}; params: " + ("; ".join(
            f"{name} ({typ}{', required' if required else ''}): {help_}"
            for name, (typ, required, help_) in spec.items()) or "none")
        for kind, (meaning, spec) in gate_checks.KINDS.items())
    base = (f"It follows the pattern {pattern['slug']!r} ({pattern['summary']})."
            if pattern else "It follows no pattern yet.")
    return (
        "You configure a recurring LLM-agent routine. Propose ONLY the settings this routine "
        "needs that its current values lack — the things specific to it: the folders it "
        "reads or writes, the machine or account it uses, its cadence, a run gate that skips a "
        "scheduled fire ONLY when there is certainly nothing to do (a check that cannot tell "
        "counts as work; every gate should carry a max_quiet backstop), a finish line when "
        "its job ends, extra permissions or rules its work needs. Propose nothing the task does "
        "not call for, never widen access 'just in case', and leave a value alone when you are "
        "unsure. Each change carries the field's COMPLETE new value as JSON.\n\n"
        f"{_roots_line(own_dir(server, slug))}\n\n"
        f"{PERMISSION_RULE}\n\n"
        f"ROUTINE {slug}. {base}\n\nWHAT IT IS FOR:\n{context[:12000]}\n\n"
        f"ITS CURRENT SETTINGS (JSON):\n{json.dumps(saved, ensure_ascii=False)[:12000]}\n\n"
        f"FIELDS YOU MAY CHANGE: {', '.join(allowed)}.\n"
        'finish_line is {"outcomes": [{"text", "judge": "run"|"you"|"date", '
        '"date": "YYYY-MM-DD" (date only)}], "until": "YYYY-MM-DD" or ""}. '
        'run_gate is {"enabled", "timeout_s", "checks": [{"id", "kind", …params}], "run_written"}. '
        'schedule is {"friendly": {"frequency": "hourly"|"daily"|"weekly"|'
        '"monthly"|"manual", "time": "HH:MM", "weekdays": [0-6, 0=Sunday]}}.\n'
        'grants is {entity-id: true/false} and an entity id is "<class>:<name>" — '
        'secret:FAU_USER, util:mail, fs-read:~/notes. NEVER a plural bucket holding bare '
        'names ({"secrets": ["FAU_USER"]} is refused), and a true row is only valid for '
        'secret:* — every other class is granted in its own field.\n'
        f'connections is {{provider: "account-label"}} and names an OAUTH provider only — '
        f'one of {providers}. A mailbox or an API the routine reaches through a UTIL is not a '
        'connection: that access is a permission or a secret, never a connections entry.\n\n'
        f"GATE CHECK KINDS:\n{kinds}\n\nPERMISSIONS:\n{perms}\n\nGENERAL RULES:\n{rules}")


def _permission(doc: dict) -> str:
    """One permission as the recommender reads it: its summary, its `effect:` lines, and the
    util verbs it reserves (`requires.utils` entries naming `<util>:<verb>`).
    """
    lines = [f"- {doc['slug']}: {doc['summary']}"]
    effect = doc.get("effect") or {}
    lines += [f"    {k.upper()}: {effect[k]}" for k in ("with", "without", "when")
              if effect.get(k)]
    if verbs := [u for u in (doc.get("requires") or {}).get("utils") or [] if ":" in u]:
        lines.append(f"    RESERVES {', '.join(verbs)}")
    return "\n".join(lines)


# -- folder grants ----------------------------------------------------------------------------
# A routine's own directory is readable and writable by every run already, so a root naming it,
# a path inside it, or a RELATIVE root (which a run resolves against it) grants nothing. The
# prompt says so; `without_own_dir` is the check no prompt can guarantee.

def own_dir(server: ServerConfig, slug: str) -> Path:
    """The routine's own directory, `~` expanded — what every run already reaches."""
    return Path(os.path.normpath(expand(str(Path(server.routines_home) / slug))))


def _roots_line(own: Path) -> str:
    """The sentence the prompt carries about folder grants."""
    return (
        "fs_read_roots and fs_write_roots are lists of ABSOLUTE paths (/abs/path or ~/path). "
        f"This routine's own directory is {own}: every run already reads and writes everything "
        "inside it (its working files, state/, scripts/), so never propose that directory, a "
        "path inside it, or a relative path — a root names a place OUTSIDE it the task needs, "
        "such as a repository it maintains.")


def without_own_dir(value: object, own: Path, held: object) -> object:
    """`value` with every root that is `own`, inside it, or relative to it removed, so such an
    entry costs the proposal that entry rather than the whole field. A root the routine ALREADY
    holds (`held`) is kept: removing the operator's own value is a change nobody asked for.
    Anything not a list is returned as it came, for the judge to refuse.
    """
    if not isinstance(value, list):
        return value
    kept = set(held) if isinstance(held, list) else set()
    return [root for root in value
            if root in kept or not (isinstance(root, str) and _inside(root, own))]


def _inside(root: str, own: Path) -> bool:
    """Whether `root` is the routine's own directory or a path under it, a relative root
    resolved against that directory. `../elsewhere` is not — the judge then refuses it as
    relative, the honest answer for a path that names no fixed place.
    """
    text = root.strip().rstrip("/") or "/"
    try:
        path = expand(text)
    except RuntimeError:
        return False
    if not path.is_absolute():
        path = own / path
    path = Path(os.path.normpath(path))
    return path == own or own in path.parents
