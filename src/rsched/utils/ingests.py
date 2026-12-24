"""A util's `ingests:` header line — whether its output carries content from OUTSIDE (D259).

A util that fetches a web page, reads a mailbox or a chat, or pulls a news group hands the run
text nobody on this instance wrote, and that text can carry instructions. The line names the
kind of outside content (`ingests: web` / `mail` / `chat` / `news` / `docs`, comma-separated,
or `none`); an absent line means the util brings nothing in. The engine reads it, transitively
over `calls:` like `net:`, to know when outside content has ENTERED a run
(`engine/reminders/provenance.py`), and nothing else reads it.

Declared by the util's author because only the author knows what the output is: a `net:
outbound` util can as well only send (a notifier) or only fetch numbers from a trusted API.
"""

from __future__ import annotations

import re
from pathlib import Path

#: The kinds of outside content. A closed set, so a typo is refused at `write_util` instead of
#: reading as a declaration that never matches anything.
SOURCES = ("web", "mail", "chat", "news", "docs")
_LINE_RE = re.compile(r"^ingests\s*:(.*)$", re.IGNORECASE)


def _values(doc: str) -> list[str] | None:
    """The line's comma-separated values, lower-cased — None when the docstring has no line."""
    for line in doc.splitlines():
        if m := _LINE_RE.match(line.strip()):
            return [v.strip().lower() for v in m.group(1).split(",") if v.strip()]
    return None


def declared(doc: str) -> tuple[str, ...]:
    """The outside-content kinds this docstring declares; empty for none or no line."""
    return tuple(v for v in _values(doc) or [] if v in SOURCES)


def problems(doc: str) -> list[str]:
    """What is wrong with the line, for `utils_header.header_problems` — [] when it is fine."""
    values = _values(doc)
    if values is None:
        return []
    unknown = [v for v in values if v not in (*SOURCES, "none", "(none)")]
    if not values or unknown:
        return [f"the docstring's 'ingests:' line must name what outside content this util "
                f"brings into a run — one or more of {', '.join(SOURCES)}, or 'none'"
                + (f"; {', '.join(repr(u) for u in unknown)} is not one" if unknown else "")]
    return []


def of_util(home: Path, name: str) -> tuple[str, ...]:
    """What a CALL of `name` brings in — its own declaration and every `calls:` sibling's, since
    a caller hands back whatever its callees fetched. Empty for an unknown util.
    """
    from rsched.execution.utils_run import util_needs

    from .utils_header import parse_header
    from .utils_lib import read_util

    found: list[str] = []
    for util in util_needs(home, name).tree:
        src = read_util(home, util)
        if src is not None:
            found += [k for k in declared(parse_header(src)["doc"]) if k not in found]
    return tuple(found)
