"""A small instance to search: one routine with a run of every kind of indexed text, one conversation,
and one archived run."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import yaml

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json


def _write_events(path, events):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for ev in events:
            fh.write(json.dumps(ev) + "\n")


def search_tree(root: Path, routine_dir: Path) -> ServerConfig:
    """Fill `routine_dir` (a routine named `alpha` under `root/routines`) and `root/conversations`;
    every text holds a word no other does. The config of that instance."""
    d = routine_dir
    (d / "LEDGER.md").write_text("# LEDGER\n\n### run 1 — zeppelin telemetry feed migrated\n",
                                 encoding="utf-8")
    (d / ".memory").mkdir()
    (d / ".memory" / "note-a.md").write_text("mnemonic pattern for retries", encoding="utf-8")
    (d / ".memory" / "INDEX.md").write_text("- [note-a](note-a.md) — xylograph", encoding="utf-8")
    (d / "stages").mkdir()
    (d / "stages" / "check.md").write_text("# Step: check\nverify the flux capacitor",
                                           encoding="utf-8")
    (d / "questions" / "pending").mkdir(parents=True)
    atomic_write_json(d / "questions" / "pending" / "q1.json",
                      {"qid": "q1", "question": "Deploy the kraken tonight?", "mode": "deferred",
                       "options": ["yes", "no"], "default": "no", "asked": "20260714-070000"})
    run = d / "runs" / "20260701-120000"
    _write_events(run / "transcript.jsonl", [
        {"type": "header", "run_id": "alpha:20260701-120000"},
        {"ts": "2026-07-01T12:00:05+00:00", "type": "assistant_action", "turn": 1,
         "phase": "gather", "payload": {"say": "quantum telemetry captured from the probe",
                                        "kind": "util", "name": "x",
                                        "note": "probe emits chartreuse pulses"}},
        {"ts": "2026-07-01T12:00:06+00:00", "type": "question", "turn": 2,
         "payload": {"qid": "q9", "mode": "blocking", "question": "proceed with the zebra?"}},
        {"ts": "2026-07-01T12:00:07+00:00", "type": "answer",
         "payload": {"qid": "q9", "text": "yes, zebra approved", "source": "web"}},
        {"ts": "2026-07-01T12:00:08+00:00", "type": "user_injection",
         "payload": {"text": "please also check the walrus feed"}},
        {"ts": "2026-07-01T12:00:09+00:00", "type": "user_injection",
         "payload": {"text": "[engine] xylophone maintenance note", "source": "engine"}},
        {"ts": "2026-07-01T12:00:20+00:00", "type": "finish", "turn": 3,
         "payload": {"status": "ok", "summary": "telemetry archived, zebra checked",
                     "authored": True}},
    ])
    (run / "result.md").write_text("Final: zebra checked.", encoding="utf-8")
    (run / "history").mkdir()
    (run / "history" / "001-early.md").write_text("archived unicorn negotiation detail",
                                                  encoding="utf-8")
    _write_events(run / "sub" / "1" / "transcript.jsonl", [
        {"ts": "2026-07-01T12:00:10+00:00", "type": "assistant_action", "turn": 1,
         "payload": {"say": "narwhal analysis in the child task", "kind": "util", "name": "x"}},
    ])
    _write_events(run / "sub" / "1" / "sub" / "2" / "transcript.jsonl", [
        {"ts": "2026-07-01T12:00:11+00:00", "type": "assistant_action", "turn": 1,
         "payload": {"say": "aardvark census by the grandchild", "kind": "util", "name": "x"}},
    ])
    old = d / "runs" / "20260601-110000"
    old.mkdir(parents=True)
    with gzip.open(old / "transcript.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": "t", "type": "assistant_action", "turn": 1,
                             "payload": {"say": "gzipped okapi survey", "kind": "util"}}) + "\n")

    conv = root / "conversations" / "c-plan"
    (conv / "runs").mkdir(parents=True)
    (conv / "routine.yaml").write_text(yaml.safe_dump(
        {"slug": "c-plan", "description": "a chat", "kind": "conversation"}), encoding="utf-8")
    (conv / "instruction.md").write_text("Help me plan the vaporwave playlist", encoding="utf-8")
    _write_events(conv / "runs" / "20260702-100000" / "transcript.jsonl", [
        {"ts": "2026-07-02T10:00:20+00:00", "type": "finish", "turn": 2,
         "payload": {"status": "ok", "summary": "playlist drafted, seventeen tracks",
                     "authored": True}},
    ])
    return ServerConfig(routines_home=root / "routines",
                        conversations_home=root / "conversations",
                        background_home=root / "background",
                        libraries_home=root / "library")
