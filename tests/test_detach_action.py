"""The `detach` action: registration + gating, the structural root-conversation gate, the
intent write, and the detached-run ask-coercion (a detached task never blocks on the user)."""

import json
from types import SimpleNamespace

import yaml

from rsched.config import ServerConfig
from rsched.engine.actions.actions import validate_action
from rsched.engine.actions.actionschema import KINDS
from rsched.engine.children import detach
from rsched.engine.loop.runtime import run_routine
from rsched.permissions import capabilities
from scripted_endpoint import WORKFLOW_MD, finish


def _ctx(tmp_path, *, home: str, slug="c-1", depth=0):
    server = SimpleNamespace(conversations_home=tmp_path / "conversations",
                             background_home=tmp_path / "background",
                             routines_home=tmp_path / "routines")
    routine = SimpleNamespace(slug=slug, dir=getattr(server, home) / slug)
    routine.dir.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(server=server, routine=routine, depth=depth,
                           granted_now=set(), granted_once=set())


def test_detach_registered_and_gated():
    assert "detach" in KINDS
    assert "detach" in capabilities.GATED_KINDS
    assert validate_action({"say": "s", "kind": "detach", "prompt": "do it"}) == []
    assert validate_action({"say": "s", "kind": "detach", "prompt": "x", "workflow": "general-task",
                            "label": "scrape"}) == []
    assert validate_action({"say": "s", "kind": "detach"})            # missing prompt → problems


def test_detach_from_conversation_writes_intent(tmp_path):
    ctx = _ctx(tmp_path, home="conversations_home")
    obs = detach.handle_detach(ctx, {"kind": "detach", "prompt": "scrape it",
                                     "workflow": "general-task", "label": "scrape"})
    assert not obs.get("rejected")
    assert obs["taskid"].startswith("bg-c-1-") and obs["label"] == "scrape"
    reqs = list((ctx.server.background_home / ".requests").glob("*.json"))
    assert len(reqs) == 1
    body = json.loads(reqs[0].read_text())
    assert body["owner"] == {"slug": "c-1", "dir": str(ctx.routine.dir)}
    assert body["prompt"] == "scrape it" and body["workflow"] == "general-task"



def test_detach_intent_carries_the_runs_folder_grants(tmp_path):
    """Folders the person allowed this conversation for its run ride the intent by config key,
    so the background task can reach them; a once-armed grant and a non-folder one do not."""
    ctx = _ctx(tmp_path, home="conversations_home")
    ctx.granted_now |= {"fs-read:/refs", "fs-write:/wt", "fs-read:/once", "util:discord"}
    ctx.granted_once.add("fs-read:/once")
    detach.handle_detach(ctx, {"kind": "detach", "prompt": "gate it"})
    body = json.loads(next((ctx.server.background_home / ".requests").glob("*.json")).read_text())
    assert body["granted_roots"] == {"fs_read_roots": ["/refs"], "fs_write_roots": ["/wt"]}

def test_detach_rejected_outside_root_conversation(tmp_path):
    for ctx in (_ctx(tmp_path, home="routines_home"),            # a scheduled routine
                _ctx(tmp_path, home="background_home"),           # a detached task itself
                _ctx(tmp_path, home="conversations_home", depth=1)):   # a within-reply child
        obs = detach.handle_detach(ctx, {"kind": "detach", "prompt": "x"})
        assert obs["rejected"] and "conversation" in obs["reason"]
    assert not list((tmp_path / "background" / ".requests").glob("*.json"))   # nothing written


def test_is_detached_run(tmp_path):
    from rsched.runs import runkind

    assert runkind.is_detached_run(_ctx(tmp_path, home="background_home")) is True
    assert runkind.is_detached_run(_ctx(tmp_path, home="conversations_home")) is False


def test_detached_run_defers_blocking_ask(tmp_path, scripted):
    """A detached task coerces every ask to deferred — it can never park in waiting_user (which
    would hold a self-update restart in 'defer' with no user to answer)."""
    bg = tmp_path / "background"
    d = bg / "bg-task"
    (d / "state").mkdir(parents=True)
    (d / "inbox").mkdir()
    (d / "routine.yaml").write_text(yaml.safe_dump({
        "slug": "bg-task", "name": "t", "enabled": True,
        "schedule": {"cron": "", "tz": "Europe/Berlin"},
        "workflow": {"library_slug": "general-task", "library_commit": ""},
        "budgets": {"max_turns": 10, "ask_timeout_min": 1}}), encoding="utf-8")
    (d / "instruction.md").write_text("do it", encoding="utf-8")
    (d / "main.md").write_text(WORKFLOW_MD, encoding="utf-8")
    (d / "LEDGER.md").write_text("# L\n", encoding="utf-8")
    server = ServerConfig()
    server.routines_home = tmp_path / "routines"
    server.background_home = bg
    scripted([{"say": "asking", "kind": "ask_user", "question": "which way?",
               "mode": "blocking", "default": "left"},
              finish(summary="did it")])
    status, _run_dir = run_routine(d, server, run_ts="20260715-120000")
    assert status == "ok"                                     # it did not block on the ask
    pend = list((d / "questions" / "pending").glob("*.json"))
    assert len(pend) == 1 and json.loads(pend[0].read_text())["mode"] == "deferred"
