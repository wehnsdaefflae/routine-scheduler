"""The `children` table covers everything the run has started: each child with how long it ran, and
the backgrounded calls in flight."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from helpers import server_for, set_capabilities
from rsched.engine.actions import executor
from rsched.engine.background.calls import BackgroundCalls, Pending
from rsched.engine.children import manager
from rsched.engine.loop.runtime import run_routine
from rsched.engine.observations.children import children
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, util

TS = "20260708-090000"


def test_a_finished_childs_elapsed_is_how_long_it_ran(tmp_path):
    """A finished child's elapsed column stops with it; counting on from its start would
    show it running for as long as its parent does."""
    mgr = manager.ChildRuns(SimpleNamespace(ctx=SimpleNamespace(run_dir=tmp_path),
                                               background=SimpleNamespace(rows=list)))
    done = threading.Event()
    done.set()
    mgr.children[1] = SimpleNamespace(n=1, label="x", workflow="general-task", mode="parallel",
                                     status="ok", summary="s", done=done,
                                     ctx=SimpleNamespace(turn=2),
                                     started_mono=100.0, ended_mono=103.0)
    assert mgr.status_table()["rows"][0]["elapsed_s"] == 3.0


def _rows(*pendings: Pending) -> list[dict]:
    """The status rows of a run holding exactly these calls."""
    calls = BackgroundCalls(SimpleNamespace())
    calls.pending = list(pendings)
    return calls.rows()


def _pending(handle: str, kind: str, alive: bool, *, turn: int = 3) -> tuple[Pending, threading.Event]:
    release = threading.Event()
    thread = threading.Thread(target=release.wait, daemon=True)
    if alive:
        thread.start()
    return Pending(handle=handle, kind=kind, brief=f"{kind} brief", turn=turn,
                   thread=thread), release


def test_the_rows_name_every_in_flight_background_call():
    running, release = _pending("bg1", "script", alive=True)
    try:
        rows = _rows(running)
        assert [r["handle"] for r in rows] == ["bg1"], rows
        row = rows[0]
        assert row["kind"] == "script"
        assert row["started_turn"] == 3
        assert row["state"] == "running"
        assert row["stoppable"] is True, "a script's process group CAN be terminated by kill"
    finally:
        release.set()


def test_a_landed_call_is_reported_as_landed_not_as_running():
    """A call that FINISHED mid-turn is still in the list until the next boundary delivers
    it, and is not reported as running."""
    landed, _ = _pending("bg2", "llm", alive=False)
    rows = _rows(landed)
    assert rows[0]["state"] == "landed", rows
    assert rows[0]["stoppable"] is False, "an llm thread has no interruption point"


def test_no_background_work_means_no_rows():
    assert _rows() == []


def test_the_observation_does_not_claim_nothing_was_started():
    """With no child but a call in flight, the table names the call instead of denying the
    work exists."""
    obs = {"kind": "children", "count": 0, "rows": [],
           "background": [{"handle": "bg1", "kind": "script", "brief": "script: seedbox-drain",
                           "started_turn": 4, "state": "running", "stoppable": True}]}
    text = children(obs)
    assert "none was started" not in text, text
    assert "bg1" in text and "seedbox-drain" in text, text


def test_the_observation_still_says_nothing_was_started_when_nothing_was():
    obs = {"kind": "children", "count": 0, "rows": [], "background": []}
    text = children(obs)
    assert "none was started" in text, text


def test_a_run_asking_for_its_children_is_shown_its_live_background_call(make_routine, scripted,
                                                               monkeypatch):
    """Through the real loop: turn 1 backgrounds a slow util, turn 2 asks `children`, and
    the answer names the handle."""
    gate = threading.Event()

    def slow(action, ctx):
        gate.wait(timeout=30)
        return {"kind": "util", "name": action.get("name"), "exit": 0,
                "stdout": "slow result", "stderr": ""}

    monkeypatch.setitem(executor.DISPATCH, "util", slow)

    d = make_routine(slug="bgsub")
    server = server_for(d)
    set_capabilities(d, actions=["memory_read", "memory_write"])

    def release_then_finish():
        gate.set()
        return finish(summary="done" + " ." * 20)

    scripted([
        {**util("websearch", args=["q"], say="Backgrounding a slow fetch."), "background": True},
        {"say": "What is running?", "kind": "children"},
        release_then_finish,
    ])
    try:
        status, run_dir = run_routine(d, server, run_ts=TS)
    finally:
        gate.set()
    assert status == "ok", status

    events, _ = read_events(run_dir / "transcript.jsonl")
    table = next(e for e in events
                 if e["type"] == "observation" and e["payload"].get("kind") == "children")
    handles = [r["handle"] for r in table["payload"].get("background") or []]
    assert handles == ["bg1"], (
        f"a backgrounded util was in flight and the table did not name it: {table['payload']}")
