"""A util's docstring HEADER, parsed — its only machine-read surface: the summary line, the
`usage:` block, and the `tags:`, `secrets:`, `calls:`, `net:` and `fs:` lines. The `secrets:`
line alone decides which credentials a call's environment carries, and an absent `net:` or
`fs:` line reads as none, so everything fails closed. `usage:` is a BLOCK, not a line: a
verb-dispatched util lists one invocation per verb, and a reader of the first line alone
learns one verb.
"""

from __future__ import annotations

import re
from typing import Any

from rsched.core.ids import is_slug

#: The exit code that means a USAGE error — the caller sent wrong arguments — as distinct
#: from a failure. Part of the util contract, so telemetry classifies on it.
USAGE_ERROR_EXIT = 2

#: `["gu", "<sibling>"]` exec sites in util or script code. The one home of this pattern:
#: every reader of a call tree out of source matches with it, so none can drift.
GU_CALL_RE = re.compile(r"""\[\s*["']gu["']\s*,\s*["']([a-z0-9][a-z0-9-]*)["']""")

_SUMMARY_RE = re.compile(r'"""(.+?)"""', re.DOTALL)
#: An `fs:` entry naming one private path: `rw <path>` or `ro <path>`.
_FS_ENTRY_RE = re.compile(r"^(ro|rw)\s+(\S.*)$")
#: Where the `usage:` block ends: at the next header key (or at a blank line).
_HEADER_KEY_RE = re.compile(r"^(tags|calls|uses|secrets|net|fs|ingests|informational-exits)\s*:",
                            re.IGNORECASE)
_NONE = ("none", "(none)")


def usage_block(doc: str) -> str:
    """The `usage:` line PLUS the lines directly under it, verbatim, joined by newline.

    The block ends at the first blank line or the next header key, and the continuation lines
    keep their author's indentation (that indentation is the table). "" when the docstring
    has no usage line.
    """
    raw = doc.splitlines()
    start = next((i for i, ln in enumerate(raw) if ln.strip().lower().startswith("usage:")), None)
    if start is None:
        return ""
    block = [raw[start].strip()]
    for line in raw[start + 1:]:
        if not line.strip() or _HEADER_KEY_RE.match(line.strip()):
            break
        block.append(line.rstrip())
    return "\n".join(block)


def parse_fs(value: str) -> tuple[bool, list[tuple[str, str]], list[str]]:
    """`(wants the run's roots?, [(mode, path)], problems)` for an `fs:` line's value.

    Entries are comma-separated and combine: `none`, `roots` (the run's granted fs roots),
    `rw <path>` and `ro <path>` (one private path). Paths come back VERBATIM — `$VAR` and `~`
    are resolved at dispatch, daemon-side, never from the run's environment. A declaration
    only ever narrows: a declared path is mounted solely when the run already holds a grant
    covering it.
    """
    roots = False
    paths: list[tuple[str, str]] = []
    problems: list[str] = []
    entries = [e.strip() for e in value.split(",") if e.strip()]
    if not entries:
        return False, [], ["fs: needs at least one entry (none | roots | rw <path> | ro <path>)"]
    for entry in entries:
        low = entry.lower()
        if low in _NONE:
            continue
        if low == "roots":
            roots = True
            continue
        m = _FS_ENTRY_RE.match(entry)
        if not m:
            problems.append(f"fs: {entry!r} is not a valid entry — use none, roots, "
                            f"'rw <path>' or 'ro <path>'")
            continue
        mode, path = m.group(1), m.group(2).strip()
        if not (path.startswith(("/", "~", "$"))):
            problems.append(f"fs: {path!r} must be an absolute path, a ~ path, or a $VAR")
            continue
        paths.append((mode, path))
    if len(entries) > 1 and any(e.lower() in _NONE for e in entries):
        problems.append("fs: 'none' cannot be combined with other entries")
    return roots, paths, problems


def parse_secret_entries(entries: list[str]) -> tuple[list[str], list[str], dict[str, set[str]]]:
    """One `secrets:` line's entries → `(names, optional names, {name: {verbs}})`.

    The entry grammar, and the ONLY place it is read:
      `NAME`            required, every call sees it
      `NAME?`           OPTIONAL — withheld silently when not granted
      `NAME@verb`       VERB-SCOPED — injected only while that verb runs
      `NAME@verb?`      both; `NAME?@verb` is accepted too
    A name is bound to several verbs by repeating it (`K@a, K@b`). `names` carries BARE names
    in every case: a marker narrows WHEN a declared secret is injected, never whether it was
    declared.
    """
    names: list[str] = []
    optional: list[str] = []
    verbs: dict[str, set[str]] = {}
    for raw in entries:
        entry = raw.strip()
        is_optional = entry.endswith("?")
        if is_optional:
            entry = entry[:-1].strip()
        name, _, verb = entry.partition("@")
        name, verb = name.strip(), verb.strip()
        if name.endswith("?"):          # `NAME?@verb` — the marker on the name side
            name, is_optional = name[:-1].strip(), True
        if not name:
            continue
        if name not in names:
            names.append(name)
        if is_optional and name not in optional:
            optional.append(name)
        if verb:
            verbs.setdefault(name, set()).add(verb)
    return names, optional, verbs


def line_value(doc: str, key: str) -> str | None:
    """What follows `key:` on the docstring's first line starting with it, unstripped; None
    when no line does.
    """
    prefix = f"{key}:"
    for line in doc.splitlines():
        if line.strip().lower().startswith(prefix):
            return line.strip()[len(prefix):]
    return None


def _listed(value: str | None) -> list[str]:
    """A comma-separated line value as its entries, with `none` and `(none)` dropped."""
    return [e.strip() for e in (value or "").split(",")
            if e.strip() and e.strip().lower() not in _NONE]


def parse_header(src: str) -> dict[str, Any]:
    """The header of a util's (or script's) source, read off its first triple-quoted string.
    Every key is always present:

      summary            the docstring's first line
      usage              the whole `usage:` block, newline-joined ("" when absent)
      tags               list of tags
      secrets            every declared name, bare — a `?` or `@verb` marker belongs to the
                         DECLARATION, never to the variable name
      optional_secrets   the names marked `?`
      verb_secrets       {name: {verbs}} for the names bound with `@`
      calls              sibling util slugs; an entry that is not a slug is dropped
      uses               what a routine's script is handed beside utils (execution/scriptapi.py)
      net                "outbound" | "none" | "" (undeclared)
      fs                 the `fs:` line's value, verbatim ("" when absent)
      fs_roots           whether it wants the run's granted roots
      fs_paths           [(mode, path)] private paths, unresolved
      doc                the docstring itself

    An absent `net:` or `fs:` line therefore reads as nothing declared, never as an error.
    """
    m = _SUMMARY_RE.search(src)
    doc = m.group(1).strip() if m else ""
    lines = [ln.strip() for ln in doc.splitlines() if ln.strip()]
    tags = line_value(doc, "tags")
    secrets, optional_secrets, verb_secrets = parse_secret_entries(
        _listed(line_value(doc, "secrets")))
    fs = (line_value(doc, "fs") or "").strip()
    fs_roots, fs_paths, _ = parse_fs(fs) if fs else (False, [], [])
    return {"summary": lines[0] if lines else "", "usage": usage_block(doc),
            "tags": [t.strip() for t in (tags or "").split(",") if t.strip()],
            "secrets": secrets, "optional_secrets": optional_secrets,
            "verb_secrets": verb_secrets,
            "calls": [c for c in _listed(line_value(doc, "calls")) if is_slug(c)],
            "uses": _listed(line_value(doc, "uses")),
            "net": (line_value(doc, "net") or "").strip().lower(),
            "fs": fs, "fs_roots": fs_roots, "fs_paths": fs_paths, "doc": doc}
