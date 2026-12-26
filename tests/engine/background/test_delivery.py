"""A backgrounded call returns a handle at once, runs beside the run's own turns, and delivers its
real observation at a later turn boundary, once — whatever it is, however it ended, and however
many others are in flight."""

import threading
from types import SimpleNamespace

from background_builders import (
    STUCK_S,
    background,
    ends,
    join_background,
    observations,
    started,
    stub_util,
)
from rsched.core.actionkinds import BACKGROUNDABLE_KINDS
from rsched.engine.actions import executor, scriptcall
from rsched.engine.actions.validate import normalize_action
from rsched.engine.background import calls
from rsched.engine.background.calls import BackgroundCalls, Pending
from rsched.engine.observations.render import format_observation
from scripted_endpoint import finish, util
from scripted_run import run_scripted

PROBE_SCRIPT = '''# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""probe — a script that prints one line.

net: none
fs: roots
secrets: (none)
"""
print("probe ran")
'''


def _land(_action, _ctx):
    """The foreground half of a stub: every call in flight has landed when it returns."""
    join_background()
    return "looked"


def test_a_flagged_call_returns_at_once_and_its_result_lands_later(
        make_routine, scripted, monkeypatch):
    """The starting turn gets a handle and is told where the result will arrive; the next turn is
    taken while the call still runs; the result is stamped with the turn that READS it."""
    working = threading.Event()

    def handler(action, ctx):
        if action.get("args"):
            assert working.wait(STUCK_S), "the run never took a turn beside the call"
            return "slow result for websearch"
        working.set()
        return _land(action, ctx)

    stub_util(monkeypatch, handler)
    _d, ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        background(util("websearch", args=["q"], say="Backgrounding a slow fetch.")),
        util("list", say="Working while it runs."),
        finish()])
    assert status == "ok"
    [first] = started(events)
    assert first["kind"] == "util" and first["handle"] == "bg1"
    assert "`bg1`" in first["note"] and "Do not re-run it" in first["note"]
    [landed] = [e for e in observations(events)
                if e["payload"].get("background") and not e["payload"].get("started")]
    assert landed["payload"]["started_turn"] == 1 and landed["turn"] == 3
    assert "slow result for websearch" in str(landed["payload"])
    assert "slow result for websearch" in str(ep.calls[2]["messages"]), "turn 3 must read it"


def test_a_background_failure_is_delivered_not_swallowed(make_routine, scripted, monkeypatch):
    """A handler that raises in its thread becomes a readable observation, as a synchronous one
    does."""
    def handler(action, ctx):
        if action.get("args"):
            raise RuntimeError("the fetch exploded")
        return _land(action, ctx)

    stub_util(monkeypatch, handler)
    *_, events = run_scripted(make_routine, scripted, [
        background(util("websearch", args=["q"], say="Backgrounding a doomed fetch.")),
        util("list", say="Carrying on."),
        finish()])
    [landed] = ends(events)
    assert "the fetch exploded" in landed["error"] and landed["engine_error"] is True


def test_any_number_of_calls_run_together_and_each_delivers(make_routine, scripted, monkeypatch):
    """There is no concurrency cap: the run's own turn budget is the limit. Each of six calls
    waits for the other five, so a cap that refused or queued one would hold them all."""
    together = threading.Barrier(6, timeout=STUCK_S)

    def handler(action, ctx):
        if action.get("args"):
            together.wait()
            return f"slow result for {action['args'][0]}"
        return _land(action, ctx)

    stub_util(monkeypatch, handler)
    _d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        *(background(util("websearch", args=[x], say=f"Backgrounding {x}.")) for x in "abcdef"),
        util("list", say="Letting them land."),
        finish()])
    assert status == "ok"
    handles = [p["handle"] for p in started(events)]
    assert handles == ["bg1", "bg2", "bg3", "bg4", "bg5", "bg6"]
    assert [(p["handle"], p["stdout"]) for p in ends(events)] == [
        (h, f"slow result for {x}") for h, x in zip(handles, "abcdef", strict=True)]


def test_a_call_that_lands_while_the_boundary_collects_is_kept_for_the_next_one():
    """A thread may finish at any instant, so `collect` decides who landed ONCE: a call that
    finishes while the boundary is at work is delivered at the next one, never dropped."""
    class _LandsWhileAsked:
        """Running the first time it is asked, finished ever after."""

        def __init__(self) -> None:
            self.asked = 0

        def is_alive(self) -> bool:
            self.asked += 1
            return self.asked == 1

    recorded: list[dict] = []
    loop = SimpleNamespace(messages=[], ctx=SimpleNamespace(
        turn=3, take_deferred_usage=lambda _key: {}, routine=SimpleNamespace(dir=None),
        transcript=SimpleNamespace(event=lambda _type, payload, turn: recorded.append(payload))))
    calls = BackgroundCalls(loop)
    ended = threading.Thread(target=lambda: None)
    calls.pending = [
        Pending(handle="bg1", kind="shell", brief="a", turn=1, thread=ended,
                result={"kind": "kill", "error": "x"}),
        Pending(handle="bg2", kind="shell", brief="b", turn=1, thread=_LandsWhileAsked(),
                result={"kind": "kill", "error": "y"})]
    calls.collect()
    assert [p.handle for p in calls.pending] == ["bg2"]
    calls.collect()
    assert calls.pending == [] and [r["handle"] for r in recorded] == ["bg1", "bg2"]


def test_a_background_thread_runs_what_the_foreground_would():
    """For every backgroundable kind the thread's callable is the synchronous path's. `script` is
    absent from `executor.DISPATCH` because its secret gate must run first, so it is named by the
    runner; an alias must become a kind the table holds, or backgrounding it raises KeyError."""
    assert "script" not in executor.DISPATCH, "a `script` entry would bypass its secret gate"
    assert calls.runner("script") is scriptcall.do_script
    for kind in set(BACKGROUNDABLE_KINDS) - {"script"}:
        assert calls.runner(kind) is executor.dispatch, kind
        runs_as = normalize_action({"say": "x", "kind": kind, "args": ["q"]})["kind"]
        assert runs_as in executor.DISPATCH, (kind, runs_as)


def test_a_backgrounded_script_runs_and_delivers_its_output(make_routine, scripted, monkeypatch):
    """A routine's own script, whose handler the dispatch table does not hold, lands its real
    output and not an engine error."""
    routine = {}

    def make(**kwargs):
        d = routine["dir"] = make_routine(**kwargs)
        (d / "scripts").mkdir(exist_ok=True)
        (d / "scripts" / "probe.py").write_text(PROBE_SCRIPT, encoding="utf-8")
        return d

    monkeypatch.setattr("rsched.execution.scripts.run_script",
                        lambda _rd, _name, _args, **_kw: (0, "probe ran", ""))
    stub_util(monkeypatch, _land)
    *_, events = run_scripted(make, scripted, [
        background({"say": "Backgrounding my own helper.", "kind": "script", "name": "probe"}),
        util("list", say="Working while it runs."),
        finish()])
    assert [p["kind"] for p in started(events)] == ["script"]
    [landed] = ends(events)
    assert "engine_error" not in landed, landed
    assert (landed["stdout"], landed["exit"]) == ("probe ran", 0)


def test_a_backgroundable_refusal_renders_without_reading_a_result_field():
    """A flagged call refused before it starts carries no result, so its rendering must not
    read one."""
    refusal = {"kind": "util", "background": True, "rejected": True,
               "reason": "REFUSED, nothing was started: a stand-in for any pre-dispatch "
                         "refusal of a flagged call."}
    text = format_observation(refusal)
    assert "REFUSED" in text, text
    assert "nothing was started" in text, text
