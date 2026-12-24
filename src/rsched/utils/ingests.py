"""A util's `ingests:` header line — whether its output carries content from OUTSIDE: text
nobody on this instance wrote, which can carry instructions. The line names the kinds
(`ingests: web, mail`, or `none`); an absent line means the util brings nothing in. Its author
declares it, because `net: outbound` cannot say whether a util fetches or only sends. The
engine reads it over the call tree to know when outside content has entered a run.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import calltree, library
from .header import parse_header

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
    """What is wrong with the line, for `headercheck.header_problems` — [] when it is fine."""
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
    found: list[str] = []
    for util in calltree.util_needs(home, name).tree:
        src = library.read_util(home, util)
        if src is not None:
            found += [k for k in declared(parse_header(src)["doc"]) if k not in found]
    return tuple(found)
