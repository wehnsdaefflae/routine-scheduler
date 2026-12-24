"""The general RULES a routine practises: which it holds, when each applies, and changing the set.

`routine.yaml`'s `rules:` holds SLUGS, never copies, so a library revision reaches every holder
at once. The set is config and no run writes it: `apply_changes` is the person's arm, called by
the web layer. The prose is the library's, edited there under its own approval.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from rsched.core.ids import is_slug
from rsched.core.paths import atomic_write_yaml, read_yaml

from . import docs

CONFIG_FILE = "routine.yaml"


def current_rules(routine_dir: Path) -> list[str]:
    """The slugs this routine holds, in order. A hand-broken file reads as "no rules" rather
    than failing a page or a boot; the strict parse is the config loader's.
    """
    try:
        raw = read_yaml(routine_dir / CONFIG_FILE, {})
    except (OSError, yaml.YAMLError):
        return []
    held = raw.get("rules") if isinstance(raw, dict) else None
    return [str(s) for s in held] if isinstance(held, list) else []


def _write_rules(routine_dir: Path, slugs: list[str]) -> None:
    """Persist the held set into routine.yaml, leaving every other key untouched."""
    path = routine_dir / CONFIG_FILE
    raw = read_yaml(path, {})
    raw["rules"] = slugs
    atomic_write_yaml(path, raw)


def summaries(rules_home: Path, slugs: list[str]) -> dict[str, str]:
    """{slug: summary} in the given order. A slug the library no longer carries keeps its own
    words, so the listing still names what the routine expects.
    """
    known = {d["slug"]: d["summary"] for d in docs.list_docs(rules_home)}
    return {slug: known.get(slug) or slug.replace("-", " ") for slug in slugs}


def when_lines(rules_home: Path, slugs: list[str]) -> list[str]:
    """`<slug> — <when it applies>` per rule, in the given order: what the prompt shows, so a run
    knows which rule to read before which moment.
    """
    known = {d["slug"]: d for d in docs.list_docs(rules_home)}
    out = []
    for slug in slugs:
        doc = known.get(slug)
        when = ((doc.get("effect") or {}).get("when") or doc.get("summary") or "") if doc \
            else "not in the library any more"
        out.append(f"{slug} — {when}")
    return out


def unknown(rules_home: Path, slugs: list[str]) -> list[str]:
    """The slugs the library holds no rule for, in order — the one reading a picker's accept and
    a proposal's filing check share.
    """
    known = set(docs.slugs(rules_home))
    return [slug for slug in slugs if not is_slug(slug) or slug not in known]


def apply_changes(rules_home: Path, routine_dir: Path, add: list[str],
                  remove: list[str]) -> tuple[list[str], list[str]]:
    """Bind and unbind rules in one config write. Returns the slugs that actually changed, as
    (added, removed), so nothing is committed or reported when nothing did. An `add` the library
    does not hold raises KeyError, before anything is written.
    """
    held = current_rules(routine_dir)
    if missing := unknown(rules_home, add):
        raise KeyError(missing[0])
    added = []
    for slug in add:
        if slug not in held:
            held.append(slug)
            added.append(slug)
    removed = [slug for slug in remove if slug in held]
    held = [slug for slug in held if slug not in set(removed)]
    if added or removed:
        _write_rules(routine_dir, held)
    return added, removed
