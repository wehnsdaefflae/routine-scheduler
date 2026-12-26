"""Parallel and sequential children share ONE path: whatever a run asks for with `mode`, the child is
isolated the same way and what it leaves is collected exactly once. A conversation branch hands back
through the same module (tests/runs/test_branches.py)."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from helpers import run_context, server_for
from rsched.engine.children import child
from rsched.engine.children.manager import ChildRuns
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, wait_, write_file
from scripted_run import PARENT, TS, run_scripted

MODES = (child.PARALLEL, child.SEQUENTIAL)


@pytest.mark.parametrize("mode", MODES)
def test_a_childs_files_summary_and_spend_reach_its_parent_once(make_routine, scripted, mode):
    """One exit is one `child_end` event, one announcement and one count of its tokens, whichever
    reporter tells the parent; its file lands in the parent's artifacts and is named by path."""
    d, ep, status, run_dir, events = run_scripted(make_routine, scripted, [
        (PARENT, {"say": "Delegating.", "kind": "child", "mode": mode, "label": "build",
                  "prompt": "CHILD-A: produce the report."}),
        ("CHILD-A", write_file("artifacts/report.md", content="# the deliverable")),
        ("CHILD-A", finish(summary="the report is written")),
        (PARENT, wait_(n=1)),
        (PARENT, write_file("state/used.txt")),     # one more boundary that could announce it
        (PARENT, finish(summary="collected")),
    ], slug="onepath")
    assert status == "ok"
    start, = [e["payload"] for e in events if e["type"] == "child_start"]
    end, = [e["payload"] for e in events if e["type"] == "child_end"]
    assert (start["mode"], end["mode"], end["status"]) == (mode, mode, "ok")
    assert end["collected"] == ["artifacts/from-sub-1/report.md"]
    assert (d / "artifacts/from-sub-1/report.md").read_text(encoding="utf-8") == "# the deliverable"
    assert (run_dir / "sub" / "1" / "transcript.jsonl").is_file()
    shown = json.dumps(ep.calls[-1]["messages"])
    assert shown.count("CHILD RUN FINISHED") == 1
    assert shown.count("from-sub-1/report.md") == 1
    assert events[-1]["usage_total"]["in"] == 10 * len(ep.calls)     # every call, the child's too


@pytest.mark.parametrize("mode", MODES)
def test_an_exit_is_collected_once_whoever_asks_first(make_routine, monkeypatch, mode):
    """A `wait`, the turn boundary and the parent's own exit all ask for finished children, and
    the escalation ladder collects its rung itself. One of them gets the child; its spend, its
    event and its usage row exist once."""
    d = make_routine(slug="collectonce")
    ctx = run_context(d, TS, server=server_for(d))
    logged: list[dict] = []
    monkeypatch.setattr("rsched.engine.children.manager.log_workflow_usage",
                        lambda *_a, **kw: logged.append(kw))
    done = threading.Event()
    done.set()
    sub_dir = ctx.run_dir / "sub" / "1"
    (sub_dir / "artifacts").mkdir(parents=True)
    (sub_dir / "artifacts" / "out.csv").write_text("a,b\n", encoding="utf-8")
    sub = SimpleNamespace(
        n=1, label="scan", workflow="general-task", mode=mode, status="ok", summary="s",
        done=done, announced=False, collected=False, collected_paths=(), parent_dir=d,
        ctx=SimpleNamespace(routine=SimpleNamespace(dir=sub_dir), usage={"in": 7, "out": 3},
                            referrals=1, turn=2, depth=1, util_stats={}, asks_deferred=0,
                            compression_stats={}))
    mgr = ChildRuns(SimpleNamespace(ctx=ctx))
    mgr.children[1] = sub

    first, second = mgr.take_finished_unannounced(), mgr.take_finished_unannounced()
    mgr._collect(sub)                                   # a reporter that holds the child itself
    assert mgr.kill_all(reason="parent run finished (ok)") == 0

    assert (first, second) == ([sub], [])
    assert sub.collected_paths == ("artifacts/from-sub-1/out.csv",)
    assert (ctx.usage["in"], ctx.usage["out"], ctx.referrals) == (7, 3, 1)
    events, _ = read_events(ctx.run_dir / "transcript.jsonl")
    assert [e["type"] for e in events if e["type"] == "child_end"] == ["child_end"]
    assert len(logged) == 1
