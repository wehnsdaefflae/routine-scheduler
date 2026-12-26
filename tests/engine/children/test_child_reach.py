"""What a child run can reach and what it holds. It reaches what the routine reaches, its roots,
its own directory and its `scripts/`; it holds nothing that is gated, whatever its parent holds."""

from __future__ import annotations

from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest

from helpers import run_context, server_config, server_for, set_capabilities
from rsched.config import ServerConfig
from rsched.core.actionkinds import KINDS
from rsched.engine.actions.create_routine.handler import handle_create_routine
from rsched.engine.actions.manage_lane import handle_manage_lane
from rsched.engine.actions.scriptcall import available_scripts, script_home
from rsched.engine.actions.validate import validate_action
from rsched.engine.children.build import _sub_routine
from rsched.engine.children.manager import ChildRuns
from rsched.engine.loop.run_context import RunContext
from rsched.engine.loop.runtime import run_routine
from rsched.permissions import availability
from rsched.permissions.capabilities import CAPABILITY_ACTIONS, GATED_KINDS
from rsched.permissions.reach import routine_root
from rsched.runs.transcript import Transcript, read_events
from scripted_endpoint import ScriptedEndpoint, ScriptedRegistry, finish, subtask, wait_

TS = "20261018-030000"
SCRIPT = '"""gate — a test tool the routine keeps.\n\nnet: none\nfs: roots\n"""\nprint("ok")\n'


def _parent(tmp_path):
    return SimpleNamespace(dir=tmp_path / "routine", models={"main": "m"},
                           permissions=["shell"], capabilities={"utils": ["shell"]},
                           fs_read_roots=[Path("/data/in")], fs_write_roots=[],
                           deliberation="low")


def test_a_child_keeps_the_parents_directory_in_its_roots(tmp_path):
    """A child's own directory moves to `sub/<n>/`, so the parent's becomes an extra root: a
    child briefed on the routine's `state/` files must be able to open them."""
    parent = _parent(tmp_path)
    sub_dir = tmp_path / "routine" / "runs" / "1" / "sub" / "1"
    ref = SimpleNamespace(name="sub-model")
    r = _sub_routine(parent, sub_dir, ref)
    assert r.dir == sub_dir
    # the parent routine dir is reachable again — configured roots still apply
    assert parent.dir in r.fs_read_roots and Path("/data/in") in r.fs_read_roots
    assert parent.dir in r.fs_write_roots
    # extension happened on COPIES — the parent's own config is untouched
    assert parent.fs_read_roots == [Path("/data/in")]
    assert parent.fs_write_roots == []


def test_a_grandchild_reaches_the_routine_and_its_own_parent(tmp_path):
    parent = _parent(tmp_path)
    ref = SimpleNamespace(name="sub-model")
    child = _sub_routine(parent, tmp_path / "routine" / "runs" / "1" / "sub" / "1", ref)
    grand = _sub_routine(child, tmp_path / "routine" / "runs" / "1" / "sub" / "2", ref)
    assert parent.dir in grand.fs_read_roots
    assert child.dir in grand.fs_read_roots


def test_write_roots_are_readable(tmp_path):
    """A write grant implies read, from the config and from a one-time grant alike: the util
    sandbox gives a write root full access, so a read gate refusing it would only keep a run
    from its own output."""
    ctx = SimpleNamespace(
        routine=SimpleNamespace(fs_read_roots=[Path("/r")],
                                fs_write_roots=[Path("/w"), Path("/shared")]),
        granted_now={"fs-read:/g-read", "fs-write:/g-write"})
    ctx._granted_paths = MethodType(RunContext._granted_paths, ctx)
    ctx.write_roots = MethodType(RunContext.write_roots, ctx)
    reads = RunContext.read_roots(ctx)
    assert Path("/r") in reads and Path("/g-read") in reads      # read grants unchanged
    assert Path("/w") in reads and Path("/g-write") in reads     # write grants imply read
    assert Path("/shared") in reads                              # a shared store is a write root


def _routine(make_routine):
    d = make_routine(slug="builder")
    (d / "scripts").mkdir()
    (d / "scripts" / "gate.py").write_text(SCRIPT, encoding="utf-8")
    (d / "runs" / TS).mkdir(parents=True)
    return d


def _child(parent: RunContext, n: int = 1) -> RunContext:
    """A child's context as `build.build_child` wires one."""
    sub = parent.run_dir / "sub" / str(n)
    (sub / "state").mkdir(parents=True)
    return RunContext(routine=_sub_routine(parent.routine, sub, SimpleNamespace(name="m")),
                      server=parent.server, registry=None, run_ts=parent.run_ts, run_dir=sub,
                      transcript=Transcript(sub / "transcript.jsonl"),
                      budgets=parent.budgets, depth=parent.depth + 1)


def _top(d, tmp_path) -> RunContext:
    return run_context(d, TS, server=server_config(libraries_home=tmp_path / "libraries",
                                                   routines_home=d.parent))


def test_a_child_and_a_grandchild_find_the_routines_scripts(make_routine, tmp_path):
    d = _routine(make_routine)
    top = _top(d, tmp_path)
    child = _child(top)
    grandchild = _child(child)
    for ctx in (top, child, grandchild):
        assert routine_root(ctx).resolve() == d.resolve()
        assert script_home(ctx, "gate").resolve() == d.resolve()
        assert "gate" in available_scripts(ctx)
    assert script_home(child, "absent") is None


def test_a_childs_own_script_comes_before_the_routines(make_routine, tmp_path):
    """The child's own dir is still asked first, as a top-level run's is: a script a child
    wrote for itself is the one its call means."""
    d = _routine(make_routine)
    child = _child(_top(d, tmp_path))
    (child.routine.dir / "scripts").mkdir()
    (child.routine.dir / "scripts" / "gate.py").write_text(SCRIPT, encoding="utf-8")
    assert script_home(child, "gate") == child.routine.dir


def test_a_child_runs_the_routines_script_from_the_routines_dir(make_routine, scripted,
                                                                  monkeypatch):
    d = _routine(make_routine)
    calls = []
    monkeypatch.setattr("rsched.execution.scripts.run_script",
                        lambda rd, name, args, **kw: calls.append((rd, name)) or (0, "ok", ""))
    scripted([
        ("(no previous runs)", subtask("CHILD-A: test the change.", label="item")),
        ("CHILD-A", {"say": "testing", "kind": "script", "name": "gate", "args": []}),
        ("CHILD-A", finish(summary="tested")),
        ("(no previous runs)", wait_(n=1)),
        ("(no previous runs)", finish(summary="collected")),
    ])
    server = ServerConfig()
    server.routines_home = d.parent
    server.libraries_home = d.parent.parent / "test-library"
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    assert calls == [(d, "gate")]                    # found, and run from the routine's home
    events, _ = read_events(run_dir / "sub" / "1" / "transcript.jsonl")
    obs = next(e["payload"] for e in events
               if e["type"] == "observation" and e["payload"].get("kind") == "script")
    assert obs["exit"] == 0 and obs["stdout"] == "ok"


def _started_child(make_routine, monkeypatch, mode: str):
    """The loop of a child whose parent holds every gated kind and was granted more on top,
    built and admitted as a run does it and never set running."""
    d = make_routine(slug="holds-all")
    set_capabilities(d, actions=list(CAPABILITY_ACTIONS), utils=["discord"], jobs="on",
                     reminders="global", runs="all")
    parent = run_context(d, TS, server=server_for(d))
    parent.routine.permissions = ["shell-access"]
    parent.registry = ScriptedRegistry(ScriptedEndpoint([]))
    parent.granted_now = {"action:shell", "util:discord", "fs-read:/refs", "fs-read:/once"}
    parent.granted_once = {"fs-read:/once"}
    monkeypatch.setattr(ChildRuns, "_start", lambda _self, _sub: None)
    sub = ChildRuns(SimpleNamespace(ctx=parent)).start_child(
        {"kind": "child", "prompt": "do x"}, mode=mode, prefix="sub")
    assert not isinstance(sub, str), sub
    return sub.loop


@pytest.mark.parametrize("mode", ["parallel", "sequential", "oversight"])
def test_a_child_holds_no_capability_its_parent_holds(make_routine, monkeypatch, mode):
    """Reach is inherited, authority is not. Every gated kind, a reserved util, the job layer and
    the reminder fields are refused to the child of a parent that holds all of them, by its
    config and by a one-run grant, and the refusal of a gated kind names the CHILD scope."""
    loop = _started_child(make_routine, monkeypatch, mode)
    grants = loop.grants
    assert (loop.ctx.routine.permissions, loop.ctx.routine.capabilities) == ([], {})
    assert not [kind for kind in GATED_KINDS if grants.allows_kind(kind)]
    for kind in set(CAPABILITY_ACTIONS) & set(KINDS):     # `detach` is refused as structural
        problems = validate_action({"say": "s", "kind": kind, "name": "x"}, grants=grants)
        assert problems and "child runs have their capabilities switched off" in problems[0]
    assert not grants.jobs_on and not grants.reminders_on and grants.run_history == "none"
    assert not grants.utils and not grants.actions
    assert set(grants.granted_now) == {"fs-read:/refs"}   # a resource, and not the once-armed one


def test_a_child_cannot_request_access(make_routine, monkeypatch):
    """A child has no page and nobody waiting: the request is refused before it is filed, and
    the way out is the hand-back."""
    loop = _started_child(make_routine, monkeypatch, "parallel")
    problems = availability.request_denial(
        loop, {"kind": "ask_user", "question": "may I?", "request": "action:shell"})
    assert problems and "child runs cannot request access" in problems[0]
    assert availability.request_denial(loop, {"kind": "ask_user", "question": "which?"}) == []


def test_a_child_neither_creates_a_routine_nor_reshapes_a_lane(make_routine, monkeypatch):
    """Both kinds queue a proposal for a top-level run with no user present. A child's is refused
    outright and queues nothing: a proposal nobody asked for traces to no run a person knows."""
    loop = _started_child(make_routine, monkeypatch, "sequential")
    ctx = loop.ctx
    monkeypatch.setattr("rsched.engine.actions.create_routine.preview.workflow_catalog",
                        lambda _server: [{"slug": "general-task"}])
    created = handle_create_routine(ctx, {
        "kind": "create_routine", "name": "New one", "target": "new-one",
        "workflow": "general-task", "prompt": "watch the page"})
    assert created["rejected"] and "child run" in created["reason"]
    lane = handle_manage_lane(ctx, {"kind": "manage_lane", "verb": "create", "name": "Morning",
                                    "members": ["holds-all"]})
    assert lane["rejected"] and "child run" in lane["reason"]
    assert not (ctx.server.routines_home / ".control" / "pending-creations").exists()
