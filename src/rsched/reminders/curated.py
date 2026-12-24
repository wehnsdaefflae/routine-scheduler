"""The CURATED reminder store: `<libraries_home>/reminders/<id>.json`, one file per reminder
beside `rules/` and `permissions/`, riding the library's git sync.

A curated reminder reaches every routine its `reach` names at that routine's next run, so a
write here is approval-gated by the engine. The file carries the definition only: each holder's
tally about it stays in the holder's own store (`store.py`).
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.paths import atomic_write_json, read_json

from .store import REACHES, Reminder, is_reminder_id, read_kind, read_stats

#: The library repo's subdir for this store.
GLOBAL_DIR = "reminders"


def reminders_home(libraries_home: Path) -> Path:
    """The curated store's directory inside a library repo, for a caller that has the repo
    root but no ServerConfig.
    """
    return Path(libraries_home) / GLOBAL_DIR


def global_path(reminders_home: Path, rid: str) -> Path:
    """The file one curated reminder lives in. Raises on anything but a plain reminder id: an
    id is a path segment.
    """
    if not is_reminder_id(rid):
        raise ValueError(f"not a reminder id: {rid!r}")
    return Path(reminders_home) / f"{rid}.json"


def global_rel(rid: str) -> str:
    """The library-repo-relative path of one curated reminder — what a commit stages."""
    if not is_reminder_id(rid):
        raise ValueError(f"not a reminder id: {rid!r}")
    return f"{GLOBAL_DIR}/{rid}.json"


def load_global(reminders_home: Path, stats: dict[str, dict] | None = None) -> list[Reminder]:
    """Every usable curated reminder in the library, carrying THIS routine's tally about each.
    A record that cannot say whom it reaches, or whose id could not be written back, is skipped.
    """
    home = Path(reminders_home)
    if not home.is_dir():
        return []
    tally = stats or {}
    out = []
    for path in sorted(home.glob("*.json")):
        rec = read_json(path, {})
        if not isinstance(rec, dict) or not rec.get("regex") or rec.get("reach") not in REACHES:
            continue
        rid = str(rec.get("id") or path.stem)
        if not is_reminder_id(rid):
            continue
        out.append(Reminder(id=rid, regex=str(rec["regex"]),
                            description=str(rec.get("description") or ""), scope="global",
                            created_run=str(rec.get("created_run") or ""),
                            stats=read_stats(tally.get(rid)), reach=str(rec["reach"]),
                            kind=read_kind(rec.get("kind"))))
    return out


def records(reminders_home: Path) -> list[dict]:
    """EVERY file in the curated store as it stands, a record `load_global` would skip
    included: the Library tab is the one surface that can take a bad one out.
    """
    home = Path(reminders_home)
    out = []
    for path in sorted(home.glob("*.json")) if home.is_dir() else []:
        rec = read_json(path, {})
        rec = rec if isinstance(rec, dict) else {}
        out.append({"id": path.stem, "regex": str(rec.get("regex") or ""),
                    "description": str(rec.get("description") or ""),
                    "reach": str(rec.get("reach") or ""),
                    "kind": read_kind(rec.get("kind")),
                    "created_run": str(rec.get("created_run") or "")})
    return out


def write_global(reminders_home: Path, reminder: Reminder) -> Path:
    """Install or replace one curated reminder. The library's copy carries no tally."""
    path = global_path(reminders_home, reminder.id)
    rec = reminder.as_record()
    atomic_write_json(path, {k: rec[k] for k in ("id", "regex", "description", "reach",
                                                  "kind", "created_run")})
    return path


def delete_global(reminders_home: Path, rid: str) -> bool:
    try:
        global_path(reminders_home, rid).unlink()
    except (OSError, ValueError):
        return False
    return True
