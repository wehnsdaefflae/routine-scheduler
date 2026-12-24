"""The HELD settings accept — a multi-field accept pressed while a run was active.

The accept stays refused during a run (it writes several owners at once, and a live run keeps
the config it booted with), but the attempt is kept: ONE record per routine under a fixed name,
so a second press REPLACES the first — a held accept is a state, not a queue. It carries the
run's `expected_end` and the `base` values it was computed against. At run end the web layer
replays it through the accept's own route, or EXPIRES it in place when a base value moved
meanwhile: an older click never overwrites a newer decision, and never half-applies.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from rsched.config.base import DEFAULT_BUDGETS
from rsched.core import spool
from rsched.core.ids import now_iso
from rsched.core.paths import read_json

from . import fields

#: The spool family under `<routines_home>/.control/`, and THE entry — one per routine.
FAMILY = "pending-accepts"
ENTRY = "pa-current.json"
#: What `spool.slugs_with` globs for (`pa-*.json` matches ENTRY).
PREFIX = "pa"


def path(routines_home: Path, slug: str) -> Path:
    """Where the routine's held accept lives."""
    return spool.spool_dir(routines_home, FAMILY, slug) / ENTRY


def expected_end(run_ts: str, budgets: dict | None) -> str | None:
    """When the active run must be over: its start plus `max_wall_clock_min`, or None when
    that budget is unlimited (-1) or the stamp is unreadable.

    `run_ts` is a run directory's `YYYYMMDD-HHMMSS` id, written in UTC. This is the ceiling the
    instance enforces, never an estimate: time spent waiting on the operator is credited back
    to the budget, so a run can beat it and cannot overrun it.
    """
    wall = (budgets or {}).get("max_wall_clock_min", DEFAULT_BUDGETS["max_wall_clock_min"])
    try:
        minutes = int(wall)
    except (TypeError, ValueError):
        return None
    if minutes < 0:
        return None
    try:
        start = datetime.strptime(run_ts, "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None
    return (start + timedelta(minutes=minutes)).astimezone().isoformat(timespec="seconds")


def hold(routines_home: Path, slug: str, *, changes: dict[str, Any], pattern: str | None,
         base: dict[str, Any], run_id: str, ends: str | None) -> dict:
    """Persist the refused accept, REPLACING any accept already held for this routine. `base`
    is what each changed field held when the accept was pressed — what `stale_keys` reads at
    run end.
    """
    record = {"slug": slug, "queued": now_iso(), "run_id": run_id, "expected_end": ends,
              "changes": dict(changes), "pattern": pattern, "base": dict(base)}
    spool.write(routines_home, FAMILY, slug, record, name=ENTRY)
    return record


def read(routines_home: Path, slug: str) -> dict | None:
    """The held accept, or None. A record with no changes and no pattern switch holds nothing
    and reads as none — the rule `drafts.read` applies.
    """
    rec = read_json(path(routines_home, slug))
    if not isinstance(rec, dict) or not isinstance(rec.get("changes"), dict):
        return None
    if not rec["changes"] and not rec.get("pattern"):
        return None
    return rec


def clear(routines_home: Path, slug: str) -> None:
    """Drop the routine's held accept."""
    path(routines_home, slug).unlink(missing_ok=True)


def expire(routines_home: Path, slug: str, stale: list[str], *, error: str = "") -> dict | None:
    """Mark the held accept EXPIRED, in place: one that vanished at run end would read exactly
    like one that applied. `stale` names the fields that moved under it (empty when it was
    refused for another reason, which `error` states). The operator's next accept replaces it.
    """
    rec = read(routines_home, slug)
    if rec is None:
        return None
    rec = {**rec, "expired": sorted(stale), "expired_at": now_iso()}
    if error:
        rec["error"] = error
    spool.write(routines_home, FAMILY, slug, rec, name=ENTRY)
    return rec


def slugs_held(routines_home: Path) -> list[str]:
    """Every routine holding an accept, in name order — what the drain iterates."""
    return spool.slugs_with(routines_home, FAMILY, PREFIX)


def stale_keys(record: dict, saved: dict) -> list[str]:
    """The changed fields whose SAVED value is no longer the one the accept was computed
    against — somebody decided those since the click. Empty means the accept still applies.
    """
    base = record.get("base") or {}
    return sorted(k for k in (record.get("changes") or {})
                  if k in fields.BY_KEY and not fields.equal(k, base.get(k), saved.get(k)))
