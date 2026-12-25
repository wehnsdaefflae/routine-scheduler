"""The setup surface's rig: a server, a routine config, and a reader of its rows by id."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace


def _server(tmp_path: Path, machines: dict | None = None) -> SimpleNamespace:
    lib = tmp_path / "lib"
    (lib / "permissions").mkdir(parents=True)
    (lib / "rules").mkdir(parents=True)
    (lib / "utils").mkdir(parents=True)
    routines = tmp_path / "routines"
    routines.mkdir(exist_ok=True)
    return SimpleNamespace(libraries_home=lib, permissions_home=lib / "permissions",
                           rules_home=lib / "rules", machines=machines or {},
                           routines_home=routines)


def _cfg(tmp_path: Path, **over) -> SimpleNamespace:
    # scheduled and enabled by default, so a "ready" fixture's schedule join reports nothing
    base = {"slug": "r", "dir": tmp_path / "r", "permissions": [], "rules": [],
            "capabilities": {"actions": [], "utils": []}, "grants": {},
            "fs_read_roots": [], "fs_write_roots": [], "machines": [], "connections": {},
            "enabled": True, "cron": "0 7 * * 1", "triggers": []}
    base.update(over)
    return SimpleNamespace(**base)


def _by_id(surface, eid):
    return next((n for n in surface["nodes"] if n["id"] == eid), None)
