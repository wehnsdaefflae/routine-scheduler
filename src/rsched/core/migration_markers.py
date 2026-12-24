"""The grammar and the ONE reader of a one-shot migration's `MIGRATION(expires=YYYY-MM-DD)`
marker, shared by the suite's hard check and 21-day warning and by the daemon's marker watch.

A marker DECLARES only when it opens its sentence: after comment or docstring punctuation, or
nothing. One that follows a word — on its line, or across a wrapped `#` comment — is prose
about a marker. The rule errs toward declaring: a false declaration reds the gate, visibly,
while a real one read as prose would let a migration quietly become permanent. A file holding
migration-shaped code or a back-compat alias table with no declared marker is reported.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import NamedTuple

#: The marker as it is WRITTEN. Whether an occurrence counts is decided by this text and by
#: where on its line it sits (`declares`).
MARKER = re.compile(r"MIGRATION\(expires=(\d{4}-\d{2}-\d{2})\)")

#: What makes an occurrence NARRATION: a word, then nothing but blanks, then the marker.
_PROSE_LEAD = re.compile(r"[0-9A-Za-z][ \t]*$")

#: Code that LOOKS like a one-shot migration: a migrate-named def/class, a `migrate-` CLI
#: command, or a migrate-named shell function in a deploy script.
_SHAPED = re.compile(r"def \w*migrat\w*|class \w*[Mm]igrat\w*|[\"']migrate-"
                     r"|^\s*\w*migrat\w*\s*\(\)\s*\{", re.MULTILINE)

#: The NAME a back-compat alias constant carries in this repo: `LEGACY_FILE`, `SETTING_ALIAS`.
#: A shim's code is not migrate-named, so this is the shape that polices it; a filename would
#: flag a protocol adapter that deprecates nothing.
_ALIAS = re.compile(r"\b(?:LEGACY_[A-Z0-9_]+|[A-Z0-9_]+_ALIAS)\b")

#: A module-level constant assigned a STRING. An alias table holds the old spelling itself, so
#: the value's shape is part of the rule: a compiled pattern under an alias-shaped name is a
#: tool, not a deprecation.
_CONST_STR = re.compile(r"^(?P<targets>[A-Z0-9_][A-Z0-9_, \t]*?)=[ \t]*[\"']", re.MULTILINE)

#: How much notice a declaration gives before its hard expiry, so the warning reaches whoever
#: wrote the migration rather than whoever ships on the day it fails.
WARN_DAYS = 21


class Declared(NamedTuple):
    """One declared expiry: the file that carries it and the date it is overdue after."""

    path: Path
    expires: str

    def days_left(self, today: date) -> int | None:
        """Days until the deadline — None when the date is malformed, so a typo is the hard
        check's to report and never reads as "not due".
        """
        try:
            return (date.fromisoformat(self.expires) - today).days
        except ValueError:
            return None


def declares(text: str, at: int) -> bool:
    """True when the marker found at offset `at` DECLARES an expiry rather than narrating one
    — the whole grammar of the module docstring.
    """
    line_start = text.rfind("\n", 0, at) + 1
    lead = text[line_start:at]
    if _PROSE_LEAD.search(lead):
        return False
    # A sentence wraps across comment lines: a marker opening a `#` line continues the previous
    # comment line's sentence, and is prose when that line ends on a word.
    if lead.strip() != "#" or line_start == 0:
        return True
    prev = text[text.rfind("\n", 0, line_start - 1) + 1:line_start - 1]
    return not (prev.lstrip().startswith("#") and _PROSE_LEAD.search(prev.rstrip()))


def _has_alias_table(text: str) -> bool:
    """True when the module keeps a pre-rename SPELLING alive in a constant."""
    return any(_ALIAS.search(m.group("targets")) for m in _CONST_STR.finditer(text))


def policed_paths(repo: Path | None = None, package: Path | None = None) -> list[Path]:
    """Every file the policy reads: the package's Python, and the deploy scripts, which migrate
    the state they keep. `tests/` is not read — its prose about a migration declares nothing,
    and reading it would double-count the deadlines `src/` already declares.
    """
    pkg = Path(package) if package else Path(__file__).resolve().parents[1]
    root = Path(repo) if repo else pkg.parent.parent
    return [*sorted(pkg.rglob("*.py")), *sorted((root / "deploy").glob("*.sh"))]


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:                 # a vanished or unreadable file is not a policy breach
        return ""


def declarations(paths: list[Path] | None = None) -> list[Declared]:
    """Every DECLARED expiry in the policed tree."""
    found: list[Declared] = []
    for path in paths if paths is not None else policed_paths():
        text = _read(path)
        found.extend(Declared(path, m.group(1)) for m in MARKER.finditer(text)
                     if declares(text, m.start()))
    return found


def undeclared(paths: list[Path] | None = None) -> list[Path]:
    """Files that must declare an expiry and do not: migration-shaped code, and the back-compat
    alias tables that code shape cannot see.
    """
    missing: list[Path] = []
    for path in paths if paths is not None else policed_paths():
        text = _read(path)
        if not text:
            continue
        if not (_SHAPED.search(text) or _has_alias_table(text)):
            continue
        if not any(declares(text, m.start()) for m in MARKER.finditer(text)):
            missing.append(path)
    return missing


def expired(today: date, paths: list[Path] | None = None) -> list[Declared]:
    """Declarations whose date has passed: the migration has converged and its code is overdue
    for deletion. A malformed date is not expired — it is the hard check's own problem.
    """
    return [d for d in declarations(paths)
            if (left := d.days_left(today)) is not None and left < 0]


def due_soon(today: date, within: int = WARN_DAYS,
             paths: list[Path] | None = None) -> list[tuple[int, Declared]]:
    """Declarations inside the warning window, soonest first, as (days left, declaration)."""
    soon = [(left, d) for d in declarations(paths)
            if (left := d.days_left(today)) is not None and 0 <= left <= within]
    return sorted(soon, key=lambda pair: (pair[0], str(pair[1].path)))
