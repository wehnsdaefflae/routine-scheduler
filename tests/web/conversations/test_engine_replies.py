"""A conversation as the engine and the runner see it: a real reply, a detach, the interactive
slots, and the home the registry scans."""

from __future__ import annotations

import asyncio
import json

import pytest
import yaml

from rsched.config import load_routine
from rsched.runs import conversations as conv_mod
from servers import seeded_server


@pytest.fixture
def server(tmp_path):
    """Tmp homes over a copy of the real library seed."""
    return seeded_server(tmp_path)


def test_runner_reserved_interactive_slots(server):
    from rsched.daemon.events import EventBus
    from rsched.daemon.runner import INTERACTIVE_SLOTS, Runner

    async def check():
        runner = Runner(server, EventBus())
        conv = conv_mod.create_conversation(server, slug="c-slot", first_message="hi")
        ccfg, _ = load_routine(conv)
        routine_dir = server.routines_home / "r-slot"
        (routine_dir / "state").mkdir(parents=True)
        (routine_dir / "routine.yaml").write_text(yaml.safe_dump(
            {"slug": "r-slot", "description": "d"}))
        (routine_dir / "instruction.md").write_text("x")
        (routine_dir / "main.md").write_text("x")
        rcfg, _ = load_routine(routine_dir)
        assert runner._sem_for(ccfg) is runner.interactive_semaphore
        assert runner._sem_for(rcfg) is runner.semaphore
        assert runner.interactive_semaphore._value == INTERACTIVE_SLOTS

    asyncio.run(check())


def test_registry_scan_conversations_home(server):
    conv_mod.create_conversation(server, slug="c-scan", first_message="hello there")
    from rsched.runs import registry

    assert "c-scan" not in registry.scan(server)                     # not a routine
    catalog = registry.scan(server, server.conversations_home)
    assert set(catalog) == {"c-scan"}
    assert catalog["c-scan"].cfg.cron == ""


def test_conversation_runs_end_to_end(server, scripted):
    """The recipe a conversation is made with drives a real engine run: work lands in artifacts/,
    the finish summary is the reply, and workflow usage counts it."""
    from rsched.engine.loop.runtime import run_routine

    d = conv_mod.create_conversation(server, slug="c-run", first_message="write me a haiku file")
    scripted([
        {"say": "Writing the artifact.", "kind": "write_file",
         "path": "artifacts/haiku.md", "content": "silent scheduler"},
        {"say": "Replying.", "kind": "finish", "status": "ok",
         "summary": "Wrote artifacts/haiku.md — a haiku about the scheduler."},
    ])
    status, _run_dir = run_routine(d, server)
    assert status == "ok"
    assert (d / "artifacts" / "haiku.md").read_text() == "silent scheduler"
    assert not (d / ".git").exists()          # the finish autocommit no-ops: unversioned
    usage = (server.routines_home / ".control" / "workflow-usage.jsonl").read_text()
    assert '"converse"' in usage and "c-run" in usage   # conversations feed the evidence stream


def test_conversation_detach_writes_intent(server, scripted):
    """A conversation holds background-tasks by default, so a `detach` passes the grant layer and
    drops the intent file the DetachedManager reads."""
    from rsched.engine.loop.runtime import run_routine

    d = conv_mod.create_conversation(server, slug="c-bg",
                                     first_message="scrape the whole site in the background")
    scripted([
        {"say": "Kicking off the scrape.", "kind": "detach", "workflow": "general-task",
         "label": "scrape", "prompt": "Scrape all 200 pages of example.com and summarize them."},
        {"say": "Replying.", "kind": "finish", "status": "ok",
         "summary": "Started the scrape in the background — I'll report back when it lands."},
    ])
    status, _ = run_routine(d, server)
    assert status == "ok"
    reqs = list((server.background_home / ".requests").glob("*.json"))
    assert len(reqs) == 1
    body = json.loads(reqs[0].read_text())
    assert body["owner"]["slug"] == "c-bg" and body["prompt"].startswith("Scrape all 200")
    assert body["workflow"] == "general-task" and body["label"] == "scrape"
