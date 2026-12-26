"""The setup surface's rig: a server, a routine config, and a reader of its rows by id."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace


def surface_server(tmp_path: Path, machines: dict | None = None) -> SimpleNamespace:
    """Empty library and routines homes, and the registered `machines`."""
    lib = tmp_path / "lib"
    (lib / "permissions").mkdir(parents=True)
    (lib / "rules").mkdir(parents=True)
    (lib / "utils").mkdir(parents=True)
    routines = tmp_path / "routines"
    routines.mkdir(exist_ok=True)
    return SimpleNamespace(libraries_home=lib, permissions_home=lib / "permissions",
                           rules_home=lib / "rules", machines=machines or {},
                           routines_home=routines)


def surface_cfg(tmp_path: Path, **over) -> SimpleNamespace:
    """A routine config with nothing left to set up: enabled and scheduled, asking for nothing."""
    base = {"slug": "r", "dir": tmp_path / "r", "permissions": [], "rules": [],
            "capabilities": {"actions": [], "utils": []}, "grants": {},
            "fs_read_roots": [], "fs_write_roots": [], "machines": [], "connections": {},
            "enabled": True, "cron": "0 7 * * 1", "triggers": []}
    base.update(over)
    return SimpleNamespace(**base)


def row_by_id(surface, eid):
    return next((n for n in surface["nodes"] if n["id"] == eid), None)


# The names these builders had; an importer still using one moves to the name on the right.
_server = surface_server
_cfg = surface_cfg
_by_id = row_by_id
