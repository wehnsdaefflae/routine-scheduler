"""A conversation's transcript as its EVENTS — the turns, messages and replies a leg is made of —
and a finished conversation on disk that holds one, ready to be forked, rewound or flagged.
"""

from __future__ import annotations

import json
from pathlib import Path

from rsched.core.paths import atomic_write_json
from rsched.runs import conversations as conv_mod

#: The framing note `boot` writes afresh on every leg (`replay: False`). It sits between the
#: previous reply and the message that opened the next, so a cut before that message takes it too.
RESUME_NOTE = {"type": "user_injection",
               "payload": {"text": "this run already ENDED (status ok) — …", "source": "engine",
                           "replay": False}}

PARENT_TS = "20260827-100000"

#: Two complete turns and a finish. Turn 1 is the fork point its readers use: everything after it
#: belongs to the parent alone.
PARENT_EVENTS = [
    {"type": "header", "run_id": f"c-p:{PARENT_TS}", "routine": "c-p",
     "workflow": {"slug": "converse", "commit": "abc", "version": 3}, "depth": 0},
    {"type": "assistant_action", "turn": 1, "usage": {"in": 900, "out": 40},
     "payload": {"kind": "read_file", "say": "orienting", "path": "state/plan.md"}},
    {"type": "observation", "turn": 1, "payload": {"kind": "read_file", "content": "PLAN"}},
    {"type": "assistant_action", "turn": 2, "usage": {"in": 1200, "out": 60},
     "payload": {"kind": "write_file", "say": "AFTER-THE-FORK", "path": "state/late.md"}},
    {"type": "observation", "turn": 2, "payload": {"kind": "write_file", "ok": True}},
    {"type": "finish", "turn": 2, "payload": {"status": "ok", "summary": "parent went on"}},
]


def turn(n: int, kind: str = "read_file", **payload) -> dict:
    """Turn `n`'s action, billed to `dummy/m`."""
    return {"ts": f"t{n}", "type": "assistant_action", "turn": n,
            "usage": {"in": 9, "out": 1, "model": "dummy/m"},
            "payload": {"kind": kind, "say": "s", **payload}}


def obs(n: int) -> dict:
    """What turn `n`'s action saw."""
    return {"ts": f"t{n}", "type": "observation", "turn": n,
            "payload": {"kind": "read_file", "path": "state/plan.md", "content": "PLAN",
                        "start_line": 1, "end_line": 1, "total_lines": 1}}


def reply(turns: int, ts: str, summary: str) -> dict:
    """The finish that ends a reply: `turns` and `ts` together are its address."""
    return {"ts": ts, "type": "finish", "turns": turns,
            "payload": {"status": "ok", "summary": summary, "authored": True}}


def said(text: str, **extra) -> dict:
    """A message delivered to the run."""
    return {"ts": "t", "type": "user_injection", "payload": {"text": text, **extra}}


def write_events(run_dir: Path, events: list[dict]) -> Path:
    """`events` as `run_dir`'s transcript, the directory made when it is missing."""
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "transcript.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    return path


def finished_conversation(server) -> Path:
    """The conversation `c-p`: one finished run holding `PARENT_EVENTS`, and one file in each
    folder a fork decides about."""
    d = conv_mod.create_conversation(server, slug="c-p", first_message="do the thing")
    run_dir = d / "runs" / PARENT_TS
    write_events(run_dir, PARENT_EVENTS)
    atomic_write_json(run_dir / "status.json", {"state": "finished", "turn": 2})
    (d / "state" / "plan.md").write_text("PLAN", encoding="utf-8")
    (d / "attachments" / "shot.png").write_bytes(b"PNG")
    (d / "artifacts" / "parents-own.md").write_text("the parent's deliverable", encoding="utf-8")
    return d
