"""Self-audit's changelog (`audit/changelog.jsonl`): which commit addressed which item, and when.

It is an archive: it links a code change to an item and never overrides an item's recorded
status. A row's `items` field is the only trusted join.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from .rows import moment

#: Item ids in HISTORICAL prose: findings and decisions only, because report ids postdate every
#: row that carries no `items` field. No digit ceiling, as in `items.reports.REF_RE`.
PROSE_ID_RE = re.compile(r"\b([FD]\d+)\b")


def read(path: Path) -> list[dict]:
    """Every changelog row in FILE ORDER (oldest first); [] when the file is absent.

    The file mixes pretty-printed and compact objects, so it is walked as a stream of JSON
    values: a line-oriented parser drops every multi-line row. A truncated tail ends the walk
    and keeps what parsed before it.
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return []
    decoder = json.JSONDecoder()
    rows: list[dict] = []
    pos, end = 0, len(raw)
    while pos < end:
        if raw[pos].isspace():
            pos += 1
            continue
        try:
            obj, pos = decoder.raw_decode(raw, pos)
        except json.JSONDecodeError:
            break
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def linked_ids(row: dict) -> set[str]:
    """The item ids the row's explicit `items` field names."""
    return {item_id for raw in (row.get("items") or []) if (item_id := str(raw).strip().upper())}


def _touched(row: dict) -> tuple[set[str], str]:
    """The ids one row touched and how they were found: `explicit`, or a `best-effort` scan of
    the prose for a row that carries no `items`.
    """
    if explicit := linked_ids(row):
        return explicit, "explicit"
    prose = " ".join(str(row.get(k) or "") for k in ("title", "summary", "detail"))
    return set(PROSE_ID_RE.findall(prose)), "best-effort"


def addressed_by_id(rows: list[dict]) -> dict[str, list[dict]]:
    """Item id → the `addressed` entries of the rows that touched it, newest first."""
    out: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        ids, link = _touched(row)
        entry = {"ts": str(row.get("ts") or ""), "commit": str(row.get("commit") or ""),
                 "run_id": str(row.get("run_id") or ""),
                 "summary": str(row.get("summary") or ""),
                 "title": str(row.get("title") or ""), "link": link}
        # Sorted, because the index breaks its ties by the order ids first appear here.
        for item_id in sorted(ids):
            out[item_id].append(entry)
    for entries in out.values():
        entries.sort(key=lambda e: moment(e["ts"]), reverse=True)
    return dict(out)
