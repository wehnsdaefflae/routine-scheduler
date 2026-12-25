"""Wrong turns folded by CAUSE: which mistake recurs, so its source — the engine, the schema or
the prompt — can be fixed.

A wrong turn is not blocked work: it is re-driven and its run goes on, so it has this fold of
its own instead of a row beside the work that did not happen. One mistake is ONE row whatever
routine made it, so `cause` masks everything that varies between two occurrences.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime

from rsched.config import ServerConfig
from rsched.engine.loop.wrongturn import EVENT
from rsched.health import correction, stream
from rsched.health.stream import DEFAULT_WINDOW_DAYS

#: How many rows the fold hands back: the head of the distribution is the actionable part.
MAX_ROWS = 40
#: The longest cause kept.
CAUSE_CHARS = 200

_TURN = re.compile(r"^\s*turn\s+\d+:\s*")
#: An inline object or list of objects, or a bracket the recorder's cut left unclosed. The
#: unclosed branches need the absence of ANY closing bracket after the opener, so a complete
#: `['a', 'b']` never reaches them.
_LISTISH = re.compile(r"\[\{.*?\}\]|\{.*?\}|\[[^\]]*\Z|\{[^}]*\Z")
#: A quoted value, or a quote the cut left open. The open branch matches only at the very end,
#: after the paired ones have had their turn.
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"|['\"][^'\"]*\Z")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def cause(detail: str) -> str:
    """The detail with what varies between occurrences of ONE mistake masked: the turn number,
    quoted values, numbers and inline objects.

    The recorder truncates a detail, so a value may arrive cut open; an open one is masked like
    a closed one, or each occurrence would keep its own value and become its own row.
    """
    text = _TURN.sub("", detail)
    text = _LISTISH.sub("{…}", text)
    text = _QUOTED.sub("'…'", text)
    text = _NUMBER.sub("N", text)
    return " ".join(text.split())[:CAUSE_CHARS]


def fold(server: ServerConfig, *, days: int = DEFAULT_WINDOW_DAYS) -> dict:
    """The last `days` of wrong turns, one row per cause, most frequent first: `count`, the
    `reason` class, `routines` and `models` as `{name: count}`, the newest raw `detail` and its
    stamp. `total` counts every wrong turn in the window, `causes` the distinct rows before
    the `MAX_ROWS` cut, so a bounded answer says what it left out.
    """
    days = stream.clamp_days(days)
    since = stream.since(days)
    corrections = correction.corrections(server.routines_home)
    rows: dict[str, dict] = {}
    newest: dict[str, datetime] = {}
    total = 0
    for when, raw in stream.window(server.routines_home, {EVENT}, since):
        rec = correction.resolve(raw, when, corrections)
        if rec is None:
            continue
        total += 1
        detail = str(rec.get("detail") or "")
        key = cause(detail)
        row = rows.setdefault(key, {"cause": key, "count": 0, "reason": "",
                                    "routines": Counter(), "models": Counter(),
                                    "detail": "", "last_ts": ""})
        row["count"] += 1
        row["routines"][str(rec.get("routine") or "")] += 1
        if rec.get("model"):
            row["models"][str(rec["model"])] += 1
        if key not in newest or when >= newest[key]:
            newest[key] = when
            row.update(reason=str(rec.get("reason") or ""), detail=detail,
                       last_ts=str(rec.get("ts") or ""))
    ordered = sorted(rows.values(), key=lambda r: (-r["count"], r["cause"]))
    out = [{**r, "routines": dict(r["routines"].most_common()),
            "models": dict(r["models"].most_common())} for r in ordered[:MAX_ROWS]]
    return {"window_days": days, "since": since.isoformat(), "total": total,
            "causes": len(ordered), "rows": out}
