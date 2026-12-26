"""How a parent ends its children: one it kills is named in the observation, and at the parent's
own exit all of them share one deadline."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from rsched.engine.children import manager
from rsched.engine.observations.render import format_observation
from rsched.runs import abortmark


def _manager_of(*subs) -> manager.ChildRuns:
    mgr = manager.ChildRuns(SimpleNamespace(ctx=None))
    mgr.children = {sub.n: sub for sub in subs}
    return mgr


def _running(n: int):
    """A child still at work, which stops only when a test says so."""
    return SimpleNamespace(n=n, done=threading.Event(), status="running",
                           abort_event=abortmark.AbortEvent(), announced=False, summary="")


def test_a_kill_ends_the_child_it_names_and_no_other():
    """The child learns who stopped it, its sibling keeps running, and the observation names the
    number the parent asked for with the status the child ended in."""
    target, sibling = _running(1), _running(2)

    def stop_when_told() -> None:
        target.abort_event.wait(10)
        target.status = "aborted"
        target.done.set()

    ending = threading.Thread(target=stop_when_told, daemon=True)
    ending.start()
    obs = _manager_of(target, sibling).kill(1)
    ending.join(10)
    assert obs == {"kind": "kill", "n": 1, "killed": True, "status": "aborted"}
    assert "parent run killed" in target.abort_event.reason
    assert not sibling.abort_event.is_set()
    assert format_observation(obs) == "OBSERVATION (kill): child run 1 terminated (aborted)."


def test_a_kill_that_has_not_landed_does_not_say_terminated():
    """A child told to stop that is still inside a model call has not terminated — the parent
    hears about its exit when it lands, like any other exit."""
    still = format_observation({"kind": "kill", "n": 1, "killed": True, "status": "stopping"})
    assert "terminated" not in still and "still winding down" in still
    assert "terminated (aborted)" in format_observation(
        {"kind": "kill", "n": 1, "killed": True, "status": "aborted"})


def test_kill_all_gives_every_child_one_shared_deadline(monkeypatch):
    """The parent's exit tells every running child to stop at once and waits one grace for
    ALL of them: one grace each would let children stuck in model calls, which no abort
    interrupts, hold a finish for a multiple of it."""
    monkeypatch.setattr(manager, "KILL_JOIN_S", 0.3)
    mgr = _manager_of(*(_running(n) for n in (1, 2, 3)))     # three that never stop
    monkeypatch.setattr(mgr, "_collect", lambda _sub: None)
    started = time.monotonic()
    killed = mgr.kill_all(reason="parent run finished (ok)")
    elapsed = time.monotonic() - started
    assert killed == 3
    assert all(s.abort_event.is_set() and s.status == "aborted" for s in mgr.children.values())
    assert elapsed < 0.6, f"waited {elapsed:.2f}s — one grace per stuck child"
