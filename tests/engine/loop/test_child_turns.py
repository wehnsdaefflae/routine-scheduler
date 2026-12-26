"""A run and its children, end to end: starting one in either mode, what its hand-back tells the
parent, and the caps on how many and how deep."""

import json
import threading

import pytest

from rsched.config import ServerConfig
from rsched.engine.children.manager import MAX_PARALLEL
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import (
    ScriptedRegistry,
    finish,
    spawn,
    subtask,
    wait_,
    write_file,
)
from scripted_run import PARENT, TS, probe, run_scripted, scripted_server


@pytest.mark.parametrize(("mode", "start_child"), [("parallel", spawn), ("sequential", subtask)])
def test_a_child_starts_without_blocking_and_hands_its_summary_back(make_routine, scripted,
                                                                    mode, start_child):
    """Both modes are ONE child run: starting it is an observation that says so and carries no
    result, its own prompt holds no routine state, its summary reaches the parent through the
    wait or the turn-boundary notice, and its spend is the parent's."""
    _d, ep, status, run_dir, events = run_scripted(make_routine, scripted, [
        (PARENT, start_child("CHILD-A: compute the answer to X.", label="research")),
        ("CHILD-A", finish(summary="X is 42, verified twice.")),
        (PARENT, wait_(all_=True)),
        (PARENT, finish(summary="Done through one child.")),
    ])
    assert status == "ok"
    [start] = [e["payload"] for e in events if e["type"] == "child_start"]
    [end] = [e["payload"] for e in events if e["type"] == "child_end"]
    assert start["mode"] == end["mode"] == mode
    assert end["status"] == "ok" and "42" in end["summary"]
    started = next(e["payload"] for e in events if e["type"] == "observation"
                   and e["payload"].get("kind") == "child")
    assert started["n"] == 1 and "X is 42" not in json.dumps(started)
    child_events, _ = read_events(run_dir / "sub" / "1" / "transcript.jsonl")
    assert child_events[0]["depth"] == 1 and child_events[0]["parent"] == f"testr:{TS}"
    child_call = next(c for c in ep.calls if "CHILD-A" in c["messages"][0]["content"])
    assert "no routine state digest" in child_call["messages"][0]["content"]
    assert "X is 42" in json.dumps(ep.calls[-1]["messages"])
    assert events[-1]["usage_total"]["in"] >= 40   # 3 parent completions + 1 child's, 10 each


def test_a_child_past_the_total_or_the_depth_cap_is_refused(make_routine, scripted):
    _d, _ep, status, run_dir, events = run_scripted(make_routine, scripted, [
        (PARENT, spawn("CHILD-1: quick job.")),
        ("CHILD-1: quick job.", spawn("GRANDCHILD: deeper.")),  # child hits the depth cap
        ("CHILD-1: quick job.", finish(summary="child done")),
        (PARENT, wait_(all_=True)),
        (PARENT, spawn("CHILD-2: second.")),
        ("CHILD-2: second.", finish(summary="child2 done")),
        (PARENT, wait_(all_=True)),
        (PARENT, spawn("CHILD-3: third.")),   # total cap (max_child_runs 2) → rejected
        (PARENT, finish(summary="parent done")),
    ], slug="capped")
    assert status == "ok"
    parent_rejects = [e for e in events if e["type"] == "observation"
                      and e["payload"]["kind"] == "child" and e["payload"].get("rejected")]
    assert len(parent_rejects) == 1 and "budget" in parent_rejects[0]["payload"]["reason"]
    sub_events, _ = read_events(run_dir / "sub" / "1" / "transcript.jsonl")
    child_reject = [e for e in sub_events if e["type"] == "observation"
                    and e["payload"].get("kind") == "child" and e["payload"].get("rejected")]
    assert child_reject and "depth" in child_reject[0]["payload"]["reason"]


def test_a_child_runs_the_library_workflow_it_was_given(make_routine, scripted, tmp_path):
    lib = tmp_path / "lib"
    (lib / "workflows").mkdir(parents=True)
    (lib / "workflows" / "echo-task.py").write_text(
        '"""Echo pattern."""\n'
        'META = {"name": "Echo", "slug": "echo-task", "description": "d", "when_to_use": "w",\n'
        '        "version": 1, "tags": ["a", "b", "c"]}\n'
        'PHASES = ["only"]\n'
        'COMPLETION = "done"\n'
        "def main():\n"
        '    """MARKER-ECHO-BODY: do the echo."""\n'
        "    echo()\n"
        "def echo():\n"
        '    """Do the echo."""\n')
    d = make_routine(slug="libpick")
    server = ServerConfig()
    server.libraries_home = lib
    ep = scripted([
        (PARENT, spawn("CHILD-E: echo it.", workflow="echo-task")),
        ("CHILD-E", finish(summary="echoed")),
        (PARENT, wait_(all_=True)),
        (PARENT, finish(summary="done")),
    ])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    child_system = next(c for c in ep.calls if "CHILD-E" in c["messages"][0]["content"])
    assert "MARKER-ECHO-BODY" in child_system["messages"][0]["content"]
    events, _ = read_events(run_dir / "transcript.jsonl")
    start = next(e for e in events if e["type"] == "child_start")
    assert start["payload"]["workflow"] == "echo-task"


def test_child_deliverables_are_collected_into_the_parent(make_routine, scripted):
    """A child hands work back by WRITING it, and the parent is told the path it landed at."""
    d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        (PARENT, subtask("CHILD-A: produce the report.", label="build")),
        ("CHILD-A", write_file("artifacts/report.md", content="# the deliverable")),
        ("CHILD-A", finish(summary="wrote artifacts/report.md")),
        (PARENT, wait_(n=1)),
        (PARENT, finish(summary="collected")),
    ], slug="collect")
    assert status == "ok"
    landed = d / "artifacts" / "from-sub-1" / "report.md"
    assert landed.is_file(), "the child's deliverable must land in the parent's artifacts/"
    assert landed.read_text(encoding="utf-8") == "# the deliverable"
    # Named whether the WAIT or the turn-boundary notice reports the exit: which one wins is a
    # timing race, so collection happens at the child's one finalization point.
    said = json.dumps(ep.calls[-1]["messages"])
    assert "artifacts/from-sub-1/report.md" in said
    # …and the exit EVENT names it too: a resumed leg rebuilds the announcement from the
    # event, and has to name the same hand-back the live one did
    end = next(e["payload"] for e in events if e["type"] == "child_end")
    assert end["collected"] == ["artifacts/from-sub-1/report.md"]


def test_a_child_that_writes_nothing_collects_nothing(make_routine, scripted):
    """The hand-back is opt-in by writing: a child with no artifacts/ hands back only its
    summary, and the announcement gains no misleading collection line."""
    d, ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [
        (PARENT, subtask("CHILD-A: just think.", label="think")),
        ("CHILD-A", finish(summary="thought about it")),
        (PARENT, wait_(n=1)),
        (PARENT, finish(summary="done")),
    ], slug="nocollect")
    assert status == "ok"
    assert not (d / "artifacts" / "from-sub-1").exists()
    assert "Collected into your artifacts/" not in json.dumps(ep.calls[-1]["messages"])
    assert "from-sub-1" not in json.dumps(ep.calls[-1]["messages"])


def test_a_child_on_an_unavailable_pattern_says_it_fell_back(make_routine, scripted):
    """The parent chose a pattern and its child runs the generic body instead: the observation
    has to say so."""
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        (PARENT, subtask("CHILD-N: one step.", label="step", workflow="no-such-pattern")),
        ("CHILD-N", finish(summary="did the step")),
        (PARENT, wait_(n=1)),
        (PARENT, finish(summary="done")),
    ], slug="fallbacknote")
    assert status == "ok"
    obs = next(e["payload"] for e in events if e["type"] == "observation"
               and e["payload"].get("kind") == "child")
    assert "no-such-pattern" in obs["note"] and "builtin fallback" in obs["note"]
    assert "builtin fallback" in json.dumps(ep.calls[-1]["messages"])


def test_a_second_sequential_child_starts_with_the_firsts_result_in_view(make_routine, scripted):
    """Each is awaited before the next, so the parent can put the first's result in the second's
    brief."""
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        (PARENT, subtask("CHILD-A: find the seed number.", label="s1")),
        ("CHILD-A", finish(summary="the seed number is 42")),
        (PARENT, wait_(n=1)),
        (PARENT, subtask("CHILD-B: double the seed 42.", label="s2")),
        ("CHILD-B", finish(summary="doubled to 84")),
        (PARENT, wait_(n=2)),
        (PARENT, finish(summary="pipeline done: 42 -> 84")),
    ], slug="pipe")
    assert status == "ok"
    ends = [e for e in events if e["type"] == "child_end"]
    assert [e["payload"]["label"] for e in ends] == ["s1", "s2"]   # sequential, in order
    second_brief = next(i for i, c in enumerate(ep.calls) if "CHILD-B" in json.dumps(c["messages"]))
    assert "the seed number is 42" in json.dumps(ep.calls[second_brief - 1]["messages"])


def test_a_childs_turn_budget_can_be_pinned(make_routine, scripted):
    """`turns` pins the child's turn budget (not the naive half-of-remainder default)."""
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        (PARENT, subtask("CHILD-T: bounded work.", label="bt", turns=3)),
        ("CHILD-T", finish(summary="did it in one")),
        (PARENT, wait_(n=1)),
        (PARENT, finish(summary="bounded child done")),
    ], slug="btask")
    assert status == "ok"
    start = next(e for e in events if e["type"] == "child_start")
    assert start["payload"]["budget"]["turns"] == 3


def test_a_child_past_the_parallel_cap_is_refused_until_one_ends(make_routine, scripted):
    """The cap bounds CONCURRENCY: a child past it never starts and the model reads why, and once
    the others have ended the same request is taken. The children block on an event the parent
    releases only after the refusal."""
    release = threading.Event()

    def blocked_child(summary):
        def reply():
            assert release.wait(timeout=30), "children were never released"
            return finish(summary=summary)
        return reply

    def release_children():
        release.set()
        return wait_(all_=True, timeout_s=60)

    replies = [(PARENT, spawn(f"CHILD-{i}: hold position.", label=f"c{i}"))
               for i in range(1, MAX_PARALLEL + 1)]
    replies += [(f"CHILD-{i}: hold position.", blocked_child(f"c{i} done"))
                for i in range(1, MAX_PARALLEL + 1)]
    replies += [
        (PARENT, spawn("CHILD-5: one too many.", label="c5")),   # 4 running → rejected
        (PARENT, release_children),
        (PARENT, spawn("CHILD-6: now there is room.", label="c6")),
        ("CHILD-6: now there is room.", finish(summary="c6 done")),
        (PARENT, wait_(all_=True, timeout_s=60)),
        (PARENT, finish(summary="cap respected")),
    ]
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, replies, slug="parcap",
                                          budgets={"max_child_runs": 8, "max_turns": 20})
    assert status == "ok"
    rejected = [e["payload"] for e in events if e["type"] == "observation"
                and e["payload"].get("kind") == "child" and e["payload"].get("rejected")]
    assert len(rejected) == 1 and rejected[0]["label"] == "c5"
    assert f"parallel cap {MAX_PARALLEL}" in rejected[0]["reason"]
    assert f"{MAX_PARALLEL} child runs already running" in rejected[0]["reason"]
    starts = [e for e in events if e["type"] == "child_start"]
    assert [e["payload"]["label"] for e in starts] == ["c1", "c2", "c3", "c4", "c6"]
    # the reason reached the model at the next turn boundary
    assert "parallel cap" in json.dumps(ep.calls[-1]["messages"])


def test_a_childs_loop_carries_its_patterns_tools_allowlist(make_routine, monkeypatch):
    """A child materialized from a pattern with a `tools:` allowlist gets that allowlist on
    its EngineLoop — the restriction must not be dropped between materialize and the loop."""
    from rsched.authoring import recipe
    from rsched.engine.budgets.ledger import Budgets
    from rsched.engine.children.build import build_child, claim_child
    from rsched.engine.loop.run_context import RunContext
    from rsched.runs.transcript import Transcript

    d = make_routine(slug="childtools")
    monkeypatch.setattr(recipe, "materialize", lambda home, slug: (
        "---\nname: T\nslug: t\nmaterialized_from: {slug: t, commit: '', version: 1}\n"
        "tools: [read_file, ask_user]\n---\n\nBody.\n"))
    from rsched.config import load_routine
    from scripted_endpoint import ScriptedEndpoint
    cfg, _ = load_routine(d)
    server = scripted_server(d)
    registry = ScriptedRegistry(ScriptedEndpoint([]))
    run_dir = d / "runs" / TS
    run_dir.mkdir(parents=True)
    ctx = RunContext(routine=cfg, server=server, registry=registry, run_ts=TS,
                     run_dir=run_dir, transcript=Transcript(run_dir / "transcript.jsonl"),
                     budgets=Budgets.from_config(cfg.budgets))
    events = []
    with ctx.sub_lock:
        n = claim_child(ctx)
    sub = build_child(ctx, {"prompt": "do a thing", "label": "c1"}, n=n, label="c1",
                      mode="parallel", emit=lambda t, p: events.append((t, p)))
    assert sub.loop.allowed_tools == {"read_file", "ask_user", "finish"}


def test_the_children_action_reports_each_childs_state(make_routine, scripted):
    """One row per child: its label, its state and, once it has finished, its summary head."""
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        (PARENT, spawn("CHILD-S: quick job.", label="s")),
        ("CHILD-S: quick job.", finish(summary="child summary here")),
        (PARENT, probe()),                       # boundary announces the exit
        (PARENT, {"say": "Checking children.", "kind": "children"}),
        (PARENT, finish(summary="done")),
    ], slug="subst")
    assert status == "ok"
    obs = [e for e in events if e["type"] == "observation"
           and e["payload"].get("kind") == "children"]
    assert obs, "no children observation recorded"
    rows = obs[-1]["payload"]["rows"]
    assert len(rows) == 1 and rows[0]["label"] == "s"
    assert rows[0]["state"] == "ok"
    assert "child summary" in rows[0]["summary_head"]
