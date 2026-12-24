"""One library document at a time: a rule, a permission, a playbook, a global reminder.

Each linter takes the raw text and the name to report it under and returns one line per
problem, so the library walk, the console's editors and `write_rule` hold a document to the
same bar.
"""

from __future__ import annotations

import json

import frontmatter
import yaml

from rsched.core.ids import is_slug
from rsched.library.assists import normalize_assists
from rsched.library.docs import EFFECT_FIELDS
from rsched.permissions.capabilities import normalize_capabilities
from rsched.permissions.declarations import normalize_expects
from rsched.reminders.checks import description_problem, reach_problem, regex_problem
from rsched.reminders.store import ID_RE

from .toolnames import tool_names

MIN_TAGS = 3
#: The shortest `effect:` sentence that can say what changes.
MIN_EFFECT_CHARS = 20


def lint_rule_text(raw: str, *, filename: str) -> list[str]:
    """A rule is principle prose: titled, tagged, non-trivial. It may say what it presumes
    (`expects:`, which grants nothing and blocks nothing); a capability key would silently do
    nothing here, so it is an error.
    """
    try:
        meta, body = frontmatter.parse(raw)
    except yaml.YAMLError as exc:
        return [f"{filename}: invalid YAML frontmatter: {exc}"]
    problems: list[str] = []
    if not body.strip().startswith("# rule:"):
        problems.append(f"{filename}: body must start with '# rule: <name> — <summary>' "
                        "(after any frontmatter)")
    if "grants" in meta or "requires" in meta:
        problems.append(f"{filename}: rules must not carry grants/requires — move the "
                        "capability to a permission doc under permissions/ (a rule may "
                        "declare `expects:`, which presumes without granting)")
    problems += [f"{filename}: {p}" for p in normalize_expects(meta.get("expects"))[1]]
    problems += tag_problems(meta, filename)
    if len(raw.strip().splitlines()) < 4:
        problems.append(f"{filename}: suspiciously short for a general rule")
    problems += [f"{filename}: {p}" for p in normalize_assists(meta.get("assists"))[1]]
    problems += _effect_problems(meta, filename, "the run reads it and applies it")
    problems += tool_names(body, filename=filename, subject="library prose")
    return problems


def lint_permission_text(raw: str, *, filename: str) -> list[str]:
    """A permission is a conduct doc: titled, with a `requires:` key naming the capabilities
    its instructions presume, and optionally `expects:` for entities nothing enforces.
    """
    try:
        meta, body = frontmatter.parse(raw)
    except yaml.YAMLError as exc:
        return [f"{filename}: invalid YAML frontmatter: {exc}"]
    problems: list[str] = []
    if not body.strip().startswith("# permission:"):
        problems.append(f"{filename}: body must start with '# permission: <name> — <summary>' "
                        "(after any frontmatter)")
    if "grants" in meta:
        problems.append(f"{filename}: grants: was renamed — permissions declare requires: "
                        "(the capabilities their instructions presume); the capabilities "
                        "themselves are per-routine config now")
    # Presuming nothing is a decision (`requires: {}`); a missing key is an oversight.
    if "requires" not in meta:
        problems.append(f"{filename}: a permission must carry a requires: key naming the "
                        "capabilities its instructions presume (use `requires: {}` when it "
                        "presumes none; pure principle prose belongs in a rule)")
    else:
        found = normalize_capabilities(meta["requires"], label="requires", requires=True)[1]
        problems += [f"{filename}: {p}" for p in found]
    problems += [f"{filename}: {p}" for p in normalize_expects(meta.get("expects"))[1]]
    problems += _effect_problems(meta, filename, "the routine can do the thing")
    problems += tool_names(body, filename=filename, subject="library prose")
    return problems


def lint_playbook_text(raw: str, *, filename: str = "MAIN.md") -> list[str]:
    """A playbook's MAIN.md: the catalog's front matter (slug, title, one-line when, axis,
    tags) and an '## Instructions' body.
    """
    try:
        meta, body = frontmatter.parse(raw)
    except yaml.YAMLError as exc:
        return [f"{filename}: invalid YAML frontmatter: {exc}"]
    problems = [f"{filename}: front matter missing {key!r}"
                for key in ("slug", "title", "when", "axis")
                if not str(meta.get(key) or "").strip()]
    slug = str(meta.get("slug") or "")
    if slug and not is_slug(slug):
        problems.append(f"{filename}: slug {slug!r} is not kebab-case")
    if "\n" in str(meta.get("when") or "").strip():
        problems.append(f"{filename}: 'when' must be a single line (the catalog entry)")
    tags = meta.get("tags")
    words = [str(t).strip() for t in tags] if isinstance(tags, list) else []
    if not any(words):
        problems.append(f"{filename}: needs at least one tag")
    # Several one-letter tags are a tags STRING read character by character, never a set
    # someone meant.
    elif len(letters := [w for w in words if len(w) == 1]) > 1:
        shown = ", ".join(repr(w) for w in letters)
        problems.append(f"{filename}: tags {shown} are single characters — a tags STRING was "
                        "read one character per tag; re-save or fix them by hand")
    if "## Instructions" not in body:
        problems.append(f"{filename}: body must have an '## Instructions' section")
    problems += tool_names(body, filename=filename, subject="library prose")
    return problems


def lint_global_reminder(raw: str, *, filename: str) -> list[str]:
    """A curated reminder: a JSON object whose id matches its filename, held to the same
    regex, consequence and reach checks the `remind` action applies.
    """
    try:
        rec = json.loads(raw)
    except ValueError as exc:
        return [f"{filename}: invalid JSON: {exc}"]
    if not isinstance(rec, dict):
        return [f"{filename}: must be a JSON object"]
    problems: list[str] = []
    rid = str(rec.get("id") or "")
    if not ID_RE.match(rid):
        problems.append(f"{filename}: id {rid!r} is not a reminder id (rem-<slug>)")
    elif f"{rid}.json" != filename:
        problems.append(f"{filename}: id {rid!r} does not match the filename")
    found = (regex_problem(rec.get("regex")), description_problem(rec.get("description")),
             reach_problem(rec.get("reach")))
    return problems + [f"{filename}: {p}" for p in found if p]


def tag_problems(meta: dict, filename: str) -> list[str]:
    """The tag bar rules and workflows share: a list of at least `MIN_TAGS` words."""
    tags = meta.get("tags")
    if tags is not None and not isinstance(tags, list):
        return [f"{filename}: tags must be a list"]
    if len([t for t in tags or [] if isinstance(t, str) and t.strip()]) < MIN_TAGS:
        return [f"{filename}: needs at least {MIN_TAGS} tags"]
    return []


def _effect_problems(meta: dict, filename: str, subject: str) -> list[str]:
    """The `effect:` block that labels the toggle holding this doc: what the routine does
    `with` it, `without` it, and `when` to hold it.

    A toggle is a comparison, and neither the title (a topic) nor the body (an instruction to
    the run) states one. Presence, a length floor and `with` differing from `without` are what
    a machine can check.
    """
    effect = meta.get("effect")
    if not isinstance(effect, dict):
        return [(f"{filename}: needs an effect: block with {list(EFFECT_FIELDS)} — what the "
                 f"routine does with this ({subject}), what it does without it, and when to "
                 "hold it. The title and the body cannot stand in: one names a topic, the "
                 "other instructs the run")]
    said = {key: str(effect.get(key) or "").strip() for key in EFFECT_FIELDS}
    problems = []
    for key, text in said.items():
        if not text:
            problems.append(f"{filename}: effect.{key} is missing")
        elif len(text) < MIN_EFFECT_CHARS:
            problems.append(f"{filename}: effect.{key} is too short to say what changes "
                            f"({text!r})")
    if said["with"] and said["with"] == said["without"]:
        problems.append(f"{filename}: effect.with and effect.without are the same sentence — "
                        "the row exists to show the DIFFERENCE between holding it and not")
    return problems
