"""The create_routine action's rig: its action body, a run context and a server with a
routines home."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

from helpers import PRODUCES
from rsched.config import ServerConfig

REPO = Path(__file__).resolve().parents[1]


SEED = REPO / "library-seed"


def _server(tmp_path):
    """Tmp homes with the REAL library-seed workflows/rules/permissions/patterns copied in,
    so scaffold's decompose degrades to its no-LLM fallback (no endpoint) and still writes a
    complete routine dir."""
    lib = tmp_path / "library"
    for kind in ("workflows", "rules", "permissions", "patterns"):
        shutil.copytree(SEED / kind, lib / kind, ignore=shutil.ignore_patterns("__pycache__"))
    s = ServerConfig()
    s.routines_home = tmp_path / "routines"
    s.routines_home.mkdir()
    s.conversations_home = tmp_path / "conversations"
    s.conversations_home.mkdir()
    s.background_home = tmp_path / "background"
    s.libraries_home = lib
    return s


def _ctx(server, *, home: str, slug="c-1", depth=0):
    routine = SimpleNamespace(slug=slug, dir=getattr(server, home) / slug)
    routine.dir.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(server=server, routine=routine, depth=depth,
                           run_id=f"{slug}:20260827-030000", user_replies=0,
                           tokens_remaining=lambda: None, add_usage=lambda _usage: None)


ACTION = {"kind": "create_routine", "target": "arxiv-reading-list",
          "name": "Arxiv reading list", "prompt": "collect new AI papers and keep a list",
          "workflow": "general-task", "produces": PRODUCES}
