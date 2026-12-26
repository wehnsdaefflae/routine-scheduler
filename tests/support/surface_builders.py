"""The setup surface's rig: a server, a routine config, and a reader of its rows by id."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from helpers import write_util
from rsched.setup.surface import routine_surface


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


class SurfaceRig:
    """A library to fill and the setup surface of the one routine `r` that draws on it. The store
    holds no secret unless a test puts one there after building this."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
        self._tmp = tmp_path
        self.server = surface_server(tmp_path)

    def cfg(self, **over: object) -> SimpleNamespace:
        """The routine's config: `over` laid over one with nothing left to set up."""
        return surface_cfg(self._tmp, **over)

    def read(self, **over: object) -> dict:
        """The whole surface of the routine so configured."""
        return routine_surface(self.server, self.cfg(**over))

    def row(self, entity: str, **over: object) -> dict | None:
        """One row of it, or None when it has nothing to say about `entity`."""
        return row_by_id(self.read(**over), entity)

    def util(self, name: str, **header: str) -> None:
        """A library util that is nothing but its declarations."""
        write_util(self.server, name, **header)

    def doc(self, kind: str, slug: str, **front: object) -> None:
        """A permission or rule of the library, by its frontmatter."""
        library_doc(self.server, kind, slug, **front)

    def routine(self, slug: str, **config: object) -> None:
        """A routine on disk, holding nothing but what `config` says."""
        d = self.server.routines_home / slug
        d.mkdir(parents=True, exist_ok=True)
        base = {"description": "t", "permissions": [], "rules": [],
                "capabilities": {"actions": [], "utils": []}}
        (d / "routine.yaml").write_text(yaml.safe_dump({**base, **config}), encoding="utf-8")


def library_doc(server: SimpleNamespace, kind: str, slug: str, **front: object) -> str:
    """Write a `permissions` or `rules` document with this frontmatter; returns its text."""
    head = yaml.safe_dump({"tags": ["a", "b", "c"], **front})
    text = f"---\n{head}---\n# {kind.removesuffix('s')}: {slug} — t\n\nbody\n"
    (server.libraries_home / kind / f"{slug}.md").write_text(text, encoding="utf-8")
    return text


# The names these builders had; an importer still using one moves to the name on the right.
_server = surface_server
_cfg = surface_cfg
_by_id = row_by_id
