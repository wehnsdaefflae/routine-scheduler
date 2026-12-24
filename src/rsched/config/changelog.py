"""The append-only record of every change to a routine's `routine.yaml`: WHAT changed and
under whose authority (`<routines>/.control/config-changes.jsonl`, one file for the instance).

A record, never a gate: a row is appended AFTER the config write has landed and cannot refuse
one, and a failed append is swallowed — so the log is a lower bound, and a row that is there
happened. It exists beside the git history because a sandboxed reader cannot run git over the
routines tree, and a commit names the door, not the before and after of each key.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl, read_jsonl

log = logging.getLogger(__name__)

FILE = "config-changes.jsonl"

#: The authority a write ran under, derived and never claimed: every config-mutating route
#: refuses the routine token, so a write that reached one ran under the operator's own. `via`
#: names the door it came in by.
OPERATOR = "operator"


def path(routines_home: str | Path) -> Path:
    return Path(routines_home) / ".control" / FILE


def _value(raw: object, key: str) -> Any:
    """One top-level key's value, or None when the mapping does not carry it. Absent and
    None are one reading, as they are to routine.yaml's own loader.
    """
    return raw.get(key) if isinstance(raw, dict) else None


def record(routines_home: str | Path, slug: str, *, fields: list[str], before: object,
           after: object, via: str = "", message: str = "") -> None:
    """Append one row for a config write that has ALREADY landed. Never raises.

    `fields` is the applied-field list the writer reports; `before`/`after` are the whole raw
    mappings, of which the row keeps only the named keys' values.
    """
    try:
        changes = {key: {"from": _value(before, key), "to": _value(after, key)}
                   for key in fields}
        append_jsonl(path(routines_home), {
            "ts": now_iso(), "routine": str(slug), "actor": OPERATOR,
            "via": str(via), "fields": list(fields), "changes": changes,
            "message": str(message)})
    except Exception:       # a lost audit line must never cost the operator his change
        log.warning("could not record a config change for %s", slug, exc_info=True)


def record_grant_decision(routine_dir: Path, before: dict, after: dict,
                          updates: dict) -> None:
    """Record one grant DECISION (`routine.record_grants`), its message spelling each row as
    allow or deny for a reader who never sees the booleans.
    """
    record(Path(routine_dir).parent, Path(routine_dir).name, fields=["grants"],
           before={"grants": before}, after={"grants": after}, via="grant decision",
           message=", ".join(f"{k}={'allow' if v else 'deny'}"
                             for k, v in sorted(updates.items())))


def rows(routines_home: str | Path, slug: str = "") -> list[dict]:
    """Every recorded change, oldest first — all of them, or one routine's. An unreadable or
    absent file is no rows, never an error, and a damaged row spoils only itself.
    """
    return [row for row in read_jsonl(path(routines_home))
            if isinstance(row, dict)
            and (not slug or str(row.get("routine") or "") == slug)]


def provenance(routines_home: str | Path, slug: str, field: str) -> dict | None:
    """The NEWEST recorded change to `slug`'s `field`, or None when nothing recorded one —
    which is a different answer from drift: the change predates the log or bypassed every
    recorded writer.
    """
    for row in reversed(rows(routines_home, slug)):
        if field in (row.get("fields") or []):
            return row
    return None
