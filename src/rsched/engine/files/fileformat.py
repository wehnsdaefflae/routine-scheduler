"""The PARSE GATE — a structured file may not stop parsing because of a write.

Schema-valid JSON can still carry a corrupted replacement, so a file that parsed BEFORE and would
not parse AFTER is refused, the file untouched. Only formats whose whole file is one document,
and only when it parsed before: repairing a broken file is what an edit is for.

`unparsed` covers what the gate exempts — a new file, one already broken, an appended record — as
a note on the observation, never a refusal.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Callable
from pathlib import Path

import yaml

#: Suffix → (parse callable, the format's name), for formats whose whole file is ONE document.
_PARSERS: dict[str, tuple[Callable[[str], object], str]] = {
    ".json": (json.loads, "JSON"),
    ".yaml": (yaml.safe_load, "YAML"),
    ".yml": (yaml.safe_load, "YAML"),
    ".toml": (tomllib.loads, "TOML"),
}

#: Suffixes whose file is one JSON record per LINE. The gate skips them: a partial line is legal
#: mid-append.
_RECORD_PER_LINE = frozenset({".jsonl", ".ndjson"})


def checks(path: Path) -> bool:
    """Is this a format the gate checks? A caller reads the old text only when it is."""
    return path.suffix.lower() in _PARSERS


def record_per_line(path: Path) -> bool:
    """Is every LINE of this file one record? Then an append without a trailing newline would
    extend the previous record instead of adding one.
    """
    return path.suffix.lower() in _RECORD_PER_LINE


def _problem(text: str, suffix: str) -> str | None:
    """The parse error for this text in that format, or None when it parses."""
    parse, _name = _PARSERS[suffix]
    try:
        parse(text)
    except (ValueError, yaml.YAMLError) as exc:
        return " ".join(str(exc).split())[:300]
    return None


def check_after(path: Path, before: str, after: str) -> str | None:
    """Why this write must be refused, or None to let it through. `before`/`after` are the
    file's whole text either side of the change.
    """
    suffix = path.suffix.lower()
    if not checks(path) or _problem(before, suffix) is not None:
        return None
    problem = _problem(after, suffix)
    if problem is None:
        return None
    _parse, name = _PARSERS[suffix]
    return (f"REFUSED — the result would not be valid {name}: {problem}. The file is "
            "UNCHANGED on disk. Re-read the region with read_file and fix the replacement; "
            "if your reply was truncated or garbled, write the smaller edit you actually "
            "meant rather than re-sending the same text.")


def unparsed(path: Path, text: str) -> dict[str, str]:
    """`{"unparsed": why}` when a body that should parse does not — else `{}`. A byte count
    cannot tell a complete body from a generation cut short; the body can.

    A whole-document format is judged ON DISK after the write; a record-per-line file on the
    body just written, since each line stands alone.
    """
    suffix = path.suffix.lower()
    if record_per_line(path):
        for n, line in enumerate(text.splitlines(), 1):
            if line.strip() and (bad := _problem(line, ".json")) is not None:
                return {"unparsed": f"has a record that does not parse as JSON (line {n} of "
                                    f"what was just written): {bad}"}
        return {}
    if not checks(path):
        return {}
    try:
        problem = _problem(path.read_text(encoding="utf-8"), suffix)
    except OSError:                      # unreadable right after writing it: nothing to say
        return {}
    _parse, name = _PARSERS[suffix]
    return {"unparsed": f"does not parse as {name}: {problem}"} if problem else {}
