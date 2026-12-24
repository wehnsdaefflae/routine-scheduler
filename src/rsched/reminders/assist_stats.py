"""A rule assist's TALLY — `<routine>/state/assists.json`, kept in the stat fields a reminder's
tally keeps (`store.STAT_FIELDS`), so every reader learns one set of names.

`library/assists.py` says what an assist is; this module is the file's whole read/write surface
and its one writer. Lenient on read, strict on write: a value a
hand edit broke reads as zeros, and every write leaves every field present.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.paths import atomic_write_json, read_json
from rsched.library.assists import Assist

from .store import STAT_FIELDS, blank_stats, read_stats


def state_path(routine_dir: Path) -> Path:
    """Where a routine's tally lives."""
    return Path(routine_dir) / "state" / "assists.json"


def read(routine_dir: Path) -> dict[str, dict]:
    """Every key in this routine's tally, each with all its stat fields. A missing or
    unreadable file reads as an empty tally: no assist has fired there yet.
    """
    raw = read_json(state_path(routine_dir), {})
    if not isinstance(raw, dict):
        return {}
    return {str(key): read_stats(value) for key, value in raw.items()}


def write(routine_dir: Path, tallies: dict[str, dict]) -> None:
    """Replace the file with `tallies`, key-sorted. Best-effort: a failed tally never fails
    the turn that produced it.
    """
    out = {key: read_stats(value) for key, value in tallies.items()}
    try:
        path = state_path(routine_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, dict(sorted(out.items())))
    except (OSError, ValueError):
        pass


def record(routine_dir: Path, key: str, field: str) -> dict:
    """Increment one field of one key's tally, off DISK, and return the tally AFTER it. A
    field that is not a stat field changes nothing.
    """
    if field not in STAT_FIELDS:
        return read(routine_dir).get(key) or blank_stats()
    tallies = read(routine_dir)
    stats = {**(tallies.get(key) or blank_stats())}
    stats[field] = int(stats.get(field) or 0) + 1
    tallies[key] = stats
    write(routine_dir, tallies)
    return stats


def record_fire(routine_dir: Path, assist: Assist) -> int:
    """Count one fire of this assist and return the new count — the denominator its outcome
    labels are read against.
    """
    return int(record(routine_dir, assist.key, "fires").get("fires") or 0)


def summary(stats: dict) -> str:
    """`31 fires: 2 could_not / 7 would_have` — the labels that have a count, for a note the
    run reads back.
    """
    counts = " / ".join(f"{n} {f}" for f in STAT_FIELDS[1:] if (n := int(stats.get(f) or 0)))
    return f"{int(stats.get('fires') or 0)} fires: {counts or 'none labelled'}"
