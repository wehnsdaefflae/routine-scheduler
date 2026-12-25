"""Access-request loops: a scripted run that asks for a grant, the answer that arrives while it
waits, and the once-only variant."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.reminders.layer import ReminderState
from rsched.permissions.grantpolicy import GrantPolicy

TS = "20260729-070000"


def _loop(tmp_path, *, grants=None, depth=0, machines=None, routine=None):
    ctx = SimpleNamespace(
        server=SimpleNamespace(libraries_home=tmp_path / "lib", machines=machines or {}),
        routine=routine or SimpleNamespace(grants={}, connections={}, machines=[],
                                           fs_read_roots=[], fs_write_roots=[],
                                           dir=tmp_path / "r"),
        depth=depth)
    return SimpleNamespace(ctx=ctx, allowed_tools=None,
                           reminders=ReminderState(),
                           grants=grants if grants is not None else GrantPolicy())


def _ask(request):
    return {"say": "s", "kind": "ask_user", "question": "why", "request": request}


def _reserve_discord(server) -> None:
    server.permissions_home.mkdir(parents=True, exist_ok=True)
    (server.permissions_home / "messaging-discord.md").write_text(
        "---\ntags: [a, b, c]\nrequires:\n  utils: [discord]\n---\n"
        "# permission: discord messaging\nbody\n", encoding="utf-8")


def _answer_when_asked(d, payload: dict) -> threading.Thread:
    def answer_soon():
        deadline = time.time() + 5
        while time.time() < deadline:
            recs = list((d / "questions" / "pending").glob("*.json"))
            if recs:
                rec = read_json(recs[0])
                atomic_write_json(d / "inbox" / f"answer-{rec['qid']}.json",
                                  {"qid": rec["qid"], "text": payload.get("text", ""),
                                   "source": "web", **payload})
                return
            time.sleep(0.02)
    t = threading.Thread(target=answer_soon)
    t.start()
    return t


def _once_loop(granted, home=None, rdir=None):
    import tempfile
    from pathlib import Path
    ctx = SimpleNamespace(granted_now=set(granted), denied_now=set(),
                          granted_once=set(granted), grant_args={}, run_ts=TS,
                          run_dir=Path(tempfile.mkdtemp()),   # where the overlay is saved
                          routine=SimpleNamespace(dir=rdir or Path("/nonexistent-routine")),
                          server=SimpleNamespace(
                              libraries_home=home or Path("/nonexistent-lib")))
    return SimpleNamespace(ctx=ctx, base_grants=GrantPolicy(), allowed_tools=None,
                           grants=GrantPolicy(), _finish_reserved=False,
                           reminders=ReminderState(),
                           action_schema=None)
