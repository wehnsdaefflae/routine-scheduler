"""Each routine's latest finish summary as an item row, and which of them the user has read.

The row's id is the RUN id, and there is one per routine because the read marker is a WATERMARK
(`{slug: newest run seen}`): a newer run resurfaces with nothing clearing the old marker. The
status reuses the item vocabulary, `open` while unread and `settled` once dismissed, so one
status filter serves the whole Messages page.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json, file_lock, read_json
from rsched.core.stamps import instant
from rsched.runs import registry

from .rows import moment


def read_marker_path(routines_home: Path) -> Path:
    return routines_home / ".control" / "summary-read.json"


def _read_map(routines_home: Path) -> dict:
    data = read_json(read_marker_path(routines_home))
    return data if isinstance(data, dict) else {}


def _update_map(routines_home: Path, edit: Callable[[dict], int]) -> int:
    """Apply `edit` to the read-marker map and write it back when it reports a change count,
    which is returned. The read and the write share the file's lock: two clicks at once would
    otherwise each write the map they read, and one would be lost.
    """
    path = read_marker_path(routines_home)
    with file_lock(path.with_name(f".{path.name}.lock")):
        read_map = _read_map(routines_home)
        changed = edit(read_map)
        if changed:
            atomic_write_json(path, read_map)
    return changed


def first_with_summary(runs: Iterable[registry.RunInfo]) -> registry.RunInfo | None:
    """Which run speaks for a routine: the newest that carries a summary, else the newest of any
    state; None when it never ran. `runs` is newest first and consumed only as far as needed,
    so a lazy caller reads the one or two runs it takes.
    """
    newest: registry.RunInfo | None = None
    for run in runs:
        newest = newest or run
        if run.summary.strip():
            return run
    return newest


def _recency(run: registry.RunInfo) -> datetime:
    """When the run last moved: its `updated` stamp, else its start. A run-ts has its own reader
    because it is UTC without saying so.
    """
    return instant(run.updated) or registry.parse_run_ts(run.ts) or moment("")


def build(server: ServerConfig) -> list[dict]:
    """One item-shaped row per routine that has ever run, newest first."""
    read_map = _read_map(server.routines_home)
    rows: list[tuple[datetime, dict]] = []
    for slug, info in registry.scan(server).items():
        last = first_with_summary(registry.runs_newest_first(info.cfg.dir, slug))
        if last is None:
            continue
        rows.append((_recency(last), {
            "id": last.run_id,
            "type": "summary",
            "status": "settled" if read_map.get(slug) == last.run_id else "open",
            "title": info.cfg.name or slug,
            "detail": last.summary,
            "origin": {"routine": slug, "run_id": last.run_id, "ts": last.ts, "commit": ""},
            "addressed": [], "evidence": [], "refs": [],
            "archive_only": False,
            "outcome": last.outcome or "",
            "run_state": last.state,
            "deliverables": last.deliverables,
            "updated": last.updated or last.ts,
        }))
    rows.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in rows]


def mark_read(routines_home: Path, run_id: str, *, read: bool) -> str:
    """Dismiss (or un-dismiss) the summary of this run. Returns the routine's slug."""
    slug = run_id.split(":", 1)[0]

    def mark(read_map: dict) -> int:
        if read:
            read_map[slug] = run_id
        else:
            read_map.pop(slug, None)
        return 1

    _update_map(routines_home, mark)
    return slug


def mark_all_read(server: ServerConfig) -> int:
    """Dismiss every currently-shown summary. Returns how many were newly dismissed."""
    shown = {row["origin"]["routine"]: row["id"] for row in build(server)}

    def mark_all(read_map: dict) -> int:
        stale = {slug: rid for slug, rid in shown.items() if read_map.get(slug) != rid}
        read_map.update(stale)
        return len(stale)

    return _update_map(server.routines_home, mark_all)
