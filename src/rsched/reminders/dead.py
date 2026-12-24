"""Retiring a reminder row by ANNOTATION: a curator marks a row in any routine's local store
dead, and the row stops firing while its tally — the evidence the pattern was too broad — stays.

The marker is a sidecar, `{"dead": {"<rid>": {by, at, reason}}}` in the holder's store file,
never a field on the row: an annotation rewrites no row, so it cannot lose a tally, and a
reader that does not know the key reads the store as before. `store` reads the key and carries
it through every rewrite; this module writes it, filters by it and shows it. Whether the
holder ever runs again is not consulted, and authorization is the engine's.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.paths import atomic_write_json, read_json

from .store import DEAD_KEY, Reminder, local_path, read_dead


def live(routine_dir: Path, stored: list[Reminder]) -> list[Reminder]:
    """The reminders that still FIRE — every one no annotation has retired. Applied where the
    live set is formed, so one filter serves every fire point.
    """
    dead = read_dead(routine_dir)
    return [r for r in stored if r.id not in dead]


def annotate(routine_dir: Path, rid: str, *, by: str, reason: str, at: str) -> dict | None:
    """Mark ONE row dead in that routine's store; return the row's record with its marker, or
    None when the store holds no such id or the reason is empty.

    Every other key of the file is written back exactly as it was read, which is what keeps the
    tally. Annotating a row that is already dead REPLACES its marker: the later reason is the
    later fact about the row.
    """
    raw = read_json(local_path(routine_dir), {})
    if not isinstance(raw, dict) or not str(reason or "").strip():
        return None
    rows = [r for r in (raw.get("reminders") or []) if isinstance(r, dict)]
    row = next((r for r in rows if str(r.get("id") or "") == str(rid)), None)
    if row is None:
        return None
    mark = {"by": str(by or ""), "at": str(at or ""), "reason": str(reason)}
    atomic_write_json(local_path(routine_dir),
                      {**raw, DEAD_KEY: {**read_dead(routine_dir), str(rid): mark}})
    return {**row, DEAD_KEY: mark}


def forget(routine_dir: Path, rid: str) -> None:
    """Drop one row's annotation — called when the row itself is DELETED, so the store keeps
    no marker for a row it no longer holds.
    """
    raw = read_json(local_path(routine_dir), {})
    marks = raw.get(DEAD_KEY) if isinstance(raw, dict) else None
    if isinstance(raw, dict) and isinstance(marks, dict) and str(rid) in marks:
        atomic_write_json(local_path(routine_dir),
                          {**raw, DEAD_KEY: {k: v for k, v in marks.items() if k != str(rid)}})


def decorate(routine_dir: Path, rows: list[Reminder]) -> list[dict]:
    """Those reminders as records, each carrying its annotation when it has one — what lets a
    surface listing the store show a retired row as retired, with the curator's reason.
    """
    dead = read_dead(routine_dir)
    return [{**r.as_record(), **({DEAD_KEY: dead[r.id]} if r.id in dead else {})}
            for r in rows]


def line(rid: str, mark: dict) -> str:
    """One line about a dead row — what the curating run reads back on its own turn."""
    return (f"{rid} marked DEAD by {mark.get('by') or 'a curator'} on "
            f"{mark.get('at') or 'an unrecorded date'}: {mark.get('reason') or ''}")
