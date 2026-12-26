"""The create_routine action's rig: its action body, a run context and a server with a
routines home."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

from helpers import PRODUCES
from rsched.config import ServerConfig

REPO = Path(__file__).resolve().parents[2]
SEED = REPO / "library-seed"


def creation_server(tmp_path):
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


def creation_ctx(server, *, home: str, slug="c-1", depth=0):
    """The run context of `slug` in the server's `home` ("conversations_home", …)."""
    routine = SimpleNamespace(slug=slug, dir=getattr(server, home) / slug)
    routine.dir.mkdir(parents=True, exist_ok=True)
    # a real run dir: the confirm gate reads the approval from its transcript
    run_dir = routine.dir / "runs" / "20260827-030000"
    run_dir.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(server=server, routine=routine, depth=depth,
                           run_id=f"{slug}:20260827-030000", user_replies=0,
                           run_dir=run_dir, root_run_dir=run_dir,
                           tokens_remaining=lambda: None, add_usage=lambda _usage: None)


def approve_draft(ctx, obs, action=None):
    """Record the USER approving the drafted routine.

    The engine writes a `question` event whose approving option carries the draft's confirm
    token and an `answer` event settling it — this writes exactly those two, then returns the
    confirming action carrying the token the preview handed out.
    """
    import json

    token = obs["confirm_token"]
    path = ctx.root_run_dir / "transcript.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        for ev in ({"type": "question",
                    "payload": {"qid": "q-go", "question": "Create it?",
                                "options": [f"Yes, create it — {token}", "Hold on"]}},
                   {"type": "answer",
                    "payload": {"qid": "q-go", "text": f"Yes, create it — {token}"}}):
            fh.write(json.dumps(ev) + "\n")
    return {**(action if action is not None else ACTION), "confirm": token}


ACTION = {"kind": "create_routine", "target": "arxiv-reading-list",
          "name": "Arxiv reading list", "prompt": "collect new AI papers and keep a list",
          "workflow": "general-task", "produces": PRODUCES}


# The names these builders had; an importer still using one moves to the name on the right.
_server = creation_server
_ctx = creation_ctx
_approve = approve_draft
