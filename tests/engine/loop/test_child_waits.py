"""Waiting for a child and ending one: what satisfies a wait, what interrupts it, and that no child
outlives its parent."""

import json
import threading
import time

from rsched.core.paths import atomic_write_json
from rsched.engine.loop.runtime import run_routine
from rsched.runs.transcript import read_events
from scripted_endpoint import (
    finish,
    spawn,
    subtask,
    wait_,
)
from scripted_run import PARENT, TS, probe, run_scripted, scripted_server


def test_finished_children_are_announced_at_the_next_turn_boundary(make_routine, scripted):
    def slow_child(summary):
        def reply():
            time.sleep(0.05)
            return finish(summary=summary)
        return reply

    def slow_probe():          # a slow PARENT turn so both children finish during it
        time.sleep(0.4)
        return probe()

    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        (PARENT, spawn("CHILD-A: research alpha.", label="a")),
        (PARENT, spawn("CHILD-B: research beta.", label="b")),
        ("CHILD-A: research alpha.", slow_child("alpha result ready")),
        ("CHILD-B: research beta.", slow_child("beta result ready")),
        (PARENT, slow_probe),   # parent works while both children finish
        (PARENT, finish(summary="collected both")),
    ], slug="par")
    assert status == "ok"
    assert len([e for e in events if e["type"] == "child_end"]) == 2
    # both finish notifications reached the parent before its last completion
    final_call = ep.calls[-1]["messages"]
    joined = json.dumps(final_call)
    assert "CHILD RUN FINISHED (parallel child run)" in joined
    assert "alpha result ready" in joined and "beta result ready" in joined


def test_a_child_that_ended_while_the_wait_was_composed_satisfies_it(make_routine, scripted):
    """A child that finishes while the parent is composing the wait action itself must satisfy the
    wait immediately — not cost the full timeout and not cost a poll tick (wait now wakes on the
    exit event)."""
    def slow_child():
        time.sleep(0.25)
        return finish(summary="quick child result")

    def compose_wait_slowly():      # the child exits during THIS completion call
        time.sleep(0.6)
        return wait_(timeout_s=30)

    t0 = time.monotonic()
    _d, ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [
        (PARENT, spawn("CHILD-Q: quick task.", label="q")),
        ("CHILD-Q", slow_child),
        (PARENT, compose_wait_slowly),
        (PARENT, finish(summary="got it")),
    ], slug="waker")
    elapsed = time.monotonic() - t0
    assert status == "ok"
    assert elapsed < 20, f"wait blocked {elapsed:.1f}s despite a finished child"   # 30s timeout = the failure mode
    joined = json.dumps(ep.calls[-1]["messages"])
    assert "quick child result" in joined


def test_a_wait_with_nothing_left_to_wait_for_returns_at_once(make_routine, scripted):
    """An any-wait after every child has exited and been announced can never be satisfied
    by a future exit — it must return immediately instead of sleeping out its timeout."""
    def slow_probe():               # child exits + gets announced during this turn
        time.sleep(0.3)
        return probe()

    t0 = time.monotonic()
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        (PARENT, spawn("CHILD-D: done fast.", label="d")),
        ("CHILD-D", finish(summary="already reported")),
        (PARENT, slow_probe),
        (PARENT, wait_(timeout_s=30)),
        (PARENT, finish(summary="moving on")),
    ], slug="nowait")
    elapsed = time.monotonic() - t0
    assert status == "ok"
    assert elapsed < 20, f"wait blocked {elapsed:.1f}s with no running children"   # 30s timeout = the failure mode
    # the wait observation reported no new exits rather than a timeout
    wait_obs = [e for e in events if e["type"] == "observation"
                and e["payload"].get("kind") == "wait"]
    assert wait_obs and wait_obs[-1]["payload"]["timed_out"] is False


def test_no_child_outlives_its_parent(make_routine, scripted):
    def sleepy():
        time.sleep(0.8)
        return finish(summary="late child")

    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        (PARENT, spawn("CHILD-L: long job.", label="long")),
        ("CHILD-L", sleepy),
        (PARENT, finish(summary="parent leaves early")),
    ], slug="leaver")
    assert status == "ok"
    fin = events[-1]
    assert "terminated at run end" in fin["payload"]["summary"]
    sub_end = next(e for e in events if e["type"] == "child_end")
    assert sub_end["payload"]["status"] == "aborted"


def test_a_wait_yields_to_a_waiting_user_message(make_routine, scripted):
    """A responsive wait YIELDS (returns interrupted_by_user) when a user message is waiting, so
    the loop drains it and the parent replies instead of freezing while the child runs."""
    d = make_routine(slug="respwait")

    def slow_child():
        time.sleep(0.5)
        return finish(summary="eventually done")

    def inject_then_wait():
        # drop a user message, THEN park — the wait must yield to it, not freeze
        atomic_write_json(d / "inbox" / "msg-1.json",
                          {"text": "quick question while you work",
                           "via": "web-converse"})   # the real writers stamp a user via
        return wait_(n=1, timeout_s=30)

    scripted([
        (PARENT, subtask("CHILD-SLOW: a long job.", label="slow")),
        ("CHILD-SLOW", slow_child),
        (PARENT, inject_then_wait),
        (PARENT, finish(summary="handled the interjection while the child ran")),
    ])
    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert status == "ok"
    wait_obs = next(e for e in events if e["type"] == "observation"
                    and e["payload"].get("kind") == "wait")
    assert wait_obs["payload"].get("interrupted_by_user") is True
    # the user message was then drained into the conversation (the parent got to respond)
    assert any(e["type"] == "user_injection" and "quick question" in (e["payload"].get("text") or "")
               for e in events)


def test_a_missing_child_refusal_names_the_action_that_lists_them(tmp_path):
    """The not-found remedy, on the child side: `kill 3` and `wait n=3` for a child that does
    not exist tell the run which action would have shown it — a refusal states the fact AND
    the way out, in one wording for both.
    """
    from types import SimpleNamespace

    from rsched.engine.children.manager import ChildRuns

    sub = SimpleNamespace(n=1, label="t", status="", mode="parallel", summary="",
                          done=threading.Event(), announced=False, collected_paths=(),
                          ctx=SimpleNamespace(turn=1))
    stub = SimpleNamespace(children={1: sub}, exit_event=threading.Event(),
                           parent=SimpleNamespace(ctx=SimpleNamespace(depth=1, run_dir=tmp_path),
                                                  background=SimpleNamespace(pending=[])))
    err = ChildRuns.kill(stub, 3)["error"]
    assert "no child run 3" in err and "`children` action lists" in err
    err = ChildRuns.wait(stub, {"n": 3, "timeout_s": 0}, poll_s=0.01,
                             aborted=threading.Event())["error"]
    assert "no child run 3" in err and "`children` action lists" in err


def test_a_wait_that_runs_out_names_the_children_still_running():
    """The wait timeout branch, at the ChildRuns level (the loop harness serializes
    completions on the ScriptedEndpoint lock, so a still-running child cannot be observed
    through it): a running child -> timed_out=True + still_running; once the child exits,
    the same wait collects it with timed_out=False."""
    from types import SimpleNamespace

    from rsched.engine.children.manager import ChildRuns

    sub = SimpleNamespace(n=1, label="t", status="", mode="parallel", summary="",
                          done=threading.Event(), announced=False,
                          collected_paths=(),
                          ctx=SimpleNamespace(turn=1))

    stub = SimpleNamespace(children={1: sub}, exit_event=threading.Event(),
                           parent=SimpleNamespace(ctx=SimpleNamespace(depth=1),
                                                  background=SimpleNamespace(pending=[])))
    def take():
        out = [x for x in stub.children.values() if x.done.is_set() and not x.announced]
        for x in out:
            x.announced = True
        return out
    stub.take_finished_unannounced = take
    stub.finished_rows = ChildRuns.finished_rows

    obs = ChildRuns.wait(stub, {"timeout_s": 0.1}, poll_s=0.01, aborted=lambda: False)
    assert obs["timed_out"] is True and obs["still_running"] == [1]

    sub.done.set()
    sub.status = "ok"
    obs = ChildRuns.wait(stub, {"timeout_s": 5}, poll_s=0.01, aborted=lambda: False)
    assert obs["timed_out"] is False
    assert [r["n"] for r in obs["finished"]] == [1] and obs["still_running"] == []
