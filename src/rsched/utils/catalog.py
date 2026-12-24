"""The util catalog: every live util with its parsed header (`list_utils`), and the two
discovery surfaces a run reads it through — the whole-library listing and the keyword search.
A staged candidate is never listed, and each rendered entry teaches the call's parameters,
or a run's first call is a guess.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .header import parse_header
from .library import STAGING_PREFIX

#: One catalog row: a util's `name` beside its parsed header (`header.parse_header`).
Entry = dict[str, Any]


def list_utils(home: Path) -> list[Entry]:
    """Every util in the library as a catalog row, sorted by name. Staged candidates and
    directories without a `main.py` are left out.
    """
    root = home / "utils"
    if not root.is_dir():
        return []
    out: list[Entry] = []
    for d in sorted(p for p in root.iterdir()
                    if p.is_dir() and not p.name.startswith(STAGING_PREFIX)):
        main_py = d / "main.py"
        if not main_py.is_file():
            continue
        out.append({"name": d.name, **parse_header(main_py.read_text(encoding="utf-8"))})
    return out


def referenced_by(home: Path, name: str) -> list[str]:
    """The utils that declare `name` on their `calls:` line — the dependents that would break
    if `name` were removed.
    """
    return sorted(u["name"] for u in list_utils(home)
                  if u["name"] != name and name in (u.get("calls") or []))


def entry_lines(u: Entry, *, full_usage: bool) -> list[str]:
    """One catalog entry: the summary line, then its usage.

    `full_usage` renders the WHOLE usage block — the only honest surface for a verb-dispatched
    util. Without it the entry shows the first form plus a count of the rest, which is what a
    listing that exists to help a run PICK a util can afford.
    """
    head = u["summary"] or u["name"]
    if not head.startswith(u["name"]):
        head = f"{u['name']} — {head}"
    lines = [f"- {head}"]
    usage = (u.get("usage") or "").splitlines()
    if not usage:
        return lines
    if full_usage:
        return lines + [f"    {ln}" for ln in usage]
    lines.append(f"    {usage[0]}")
    if len(usage) > 1:
        lines.append(f'      … +{len(usage) - 1} more form(s): list args=["{u["name"]}"]')
    return lines


def catalog_text(home: Path) -> str:
    """The whole-library listing a run gets from the util action's `name=list`."""
    utils = list_utils(home)
    if not utils:
        return ("(no global utils yet — create one with the write_util action when you need "
                "to run code)")
    lines = []
    for u in utils:
        lines += entry_lines(u, full_usage=False)
    lines.append('\nCall shape: {"say": "…", "kind": "util", "name": "<name>", '
                 '"args": ["<arg>", "--flag"]} — args is a JSON array of strings.')
    lines.append('Read a util\'s source with {"kind": "util", "name": "show", '
                 '"args": ["<name>"]} — do this before revising one with write_util.')
    return "\n".join(lines)


def search_utils(home: Path, query: str, limit: int = 12) -> list[Entry]:
    """The `limit` catalog entries most relevant to a free-text query, ranked in process.

    Each query term is matched case-insensitively; a hit in the NAME weighs most, then tags,
    then summary, then usage — the whole block, so a verb named only on a continuation line
    still ranks its util. A util matching nothing is dropped; ties break on name.
    """
    terms = [t for t in re.split(r"[^a-z0-9]+", query.lower()) if t]
    if not terms:
        return []
    scored: list[tuple[int, str, Entry]] = []
    for u in list_utils(home):
        name = u["name"].lower()
        tags = " ".join(u.get("tags") or []).lower()
        summary = (u.get("summary") or "").lower()
        usage = (u.get("usage") or "").lower()
        score = 0
        for t in terms:
            if t in name:
                score += 8
            if t in tags:
                score += 4
            if t in summary:
                score += 2
            if t in usage:
                score += 1
        if score:
            scored.append((score, u["name"], u))
    scored.sort(key=lambda s: (-s[0], s[1]))
    return [u for _score, _name, u in scored[:limit]]


def search_listing(home: Path, query: str, limit: int = 12) -> str:
    """`search_utils` rendered: summary plus the FULL usage block per hit — a caller that
    searched is about to call. It always names the full catalog as the floor, so a retrieval
    miss never hides a tool.
    """
    hits = search_utils(home, query, limit=limit)
    floor = ('The FULL catalog is always in your CAPABILITIES section (grouped by category), '
             'so nothing is hidden — scan it directly if nothing above fits, or write a new '
             'util with write_util. Run `util name=list args=["<name>"]` for a util\'s '
             'exact flags.')
    if not hits:
        return f"No util name/tags/summary/usage matched {query!r}. " + floor
    lines = []
    for u in hits:
        lines += entry_lines(u, full_usage=True)
    lines.append("\nClosest matches only. " + floor)
    return "\n".join(lines)
