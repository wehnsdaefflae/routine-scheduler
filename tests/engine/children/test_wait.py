"""`wait` covers a run's backgrounded calls as well as its children: it returns on the next exit or
landing, names what landed and what still runs, and never sleeps when nothing is in flight."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from rsched.engine.background.calls import Pending
from rsched.engine.children import wait
from rsched.engine.children.manager import ChildRuns
from rsched.engine.observations.render import format_observation


def _call(release: threading.Event, handle: str = "bg1") -> Pending:
    """A REAL pending background call whose thread runs until `release` is set."""
    thread = threading.Thread(target=release.wait, args=(10,), daemon=True)
    thread.start()
    return Pending(handle=handle, kind="shell", brief="pytest", turn=1, thread=thread)


def _children_of(children: dict | None = None, background: list | None = None):
    """A ChildRuns's surface as `wait.wait` reads it: the children plus the parent loop."""
    parent = SimpleNamespace(ctx=SimpleNamespace(depth=1),
                             background=SimpleNamespace(pending=background or []))
    subs = SimpleNamespace(children=children or {}, exit_event=threading.Event(), parent=parent)
    subs.take_finished_unannounced = list
    subs.finished_rows = ChildRuns.finished_rows
    return subs


def _wait(subs, **action):
    return wait.wait(subs, action, poll_s=0.01, aborted=lambda: False)


def test_with_no_child_a_wait_waits_for_the_background_call_and_names_its_landing():
    release = threading.Event()
    subs = _children_of(background=[_call(release)])
    threading.Timer(0.05, release.set).start()
    started = time.monotonic()
    obs = _wait(subs, timeout_s=5)
    assert time.monotonic() - started < 3                   # woke on the landing, not the timeout
    assert obs["timed_out"] is False and obs["background_landed"] == ["bg1"]
    seen = format_observation(obs)
    assert "bg1 LANDED" in seen and "follows below" in seen


def test_a_still_running_call_times_out_and_is_named_as_still_running():
    release = threading.Event()
    obs = _wait(_children_of(background=[_call(release)]), timeout_s=0.1)
    release.set()
    assert obs["timed_out"] is True and obs["background_running"] == ["bg1"]
    assert "background still running: bg1" in format_observation(obs)


def test_an_any_wait_with_a_running_child_still_ends_on_a_background_landing():
    """A child is busy when a backgrounded call lands: a plain wait returns then, naming the
    child as still running."""
    child = SimpleNamespace(n=1, label="t", status="", mode="parallel", summary="",
                            done=threading.Event(), announced=False, collected_paths=(),
                            ctx=SimpleNamespace(turn=1))
    release = threading.Event()
    subs = _children_of({1: child}, [_call(release, "bg4")])
    threading.Timer(0.05, release.set).start()
    obs = _wait(subs, timeout_s=5)
    assert obs["timed_out"] is False and obs["background_landed"] == ["bg4"]
    assert obs["still_running"] == [1]


def test_all_waits_for_every_background_call_as_well_as_every_child():
    release = threading.Event()
    obs = _wait(_children_of(background=[_call(release)]), all=True, timeout_s=0.1)
    assert obs["timed_out"] is True
    release.set()
    assert _wait(_children_of(background=[_call(release)]), all=True, timeout_s=2)["timed_out"] is False


def test_with_nothing_in_flight_the_wait_says_so_at_once():
    obs = _wait(_children_of(), timeout_s=60)
    assert "nothing to wait for" in obs["error"]
    assert format_observation(obs).startswith("OBSERVATION (wait FAILED): nothing to wait for")
