"""Builders for a run that BACKGROUNDS calls: the flagged action, a `util` whose calls a test
drives, the wait for every backgrounded thread, and the readers of what the transcript recorded.
Nothing here sleeps: a test decides when a call lands, so an ordering it asserts is a fact.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from rsched.engine.actions import executor
from rsched.engine.loop.run_context import BACKGROUND_THREAD_PREFIX

#: How long any builder waits before it calls the other side stuck, never a pace.
STUCK_S = 20.0


def background(action: dict) -> dict:
    """`action`, marked to run in the background."""
    return {**action, "background": True}


def cancel(handle: str) -> dict:
    """The action that cancels one backgrounded call."""
    return {"say": "Dropping it.", "kind": "kill", "handle": handle}


def util_result(action: dict, stdout: str = "ran") -> dict:
    """The observation of a util call that exited 0."""
    return {"kind": "util", "name": action.get("name"), "exit": 0, "stdout": stdout,
            "stderr": ""}


def stub_util(monkeypatch, handler: Callable[[dict, object], object]) -> None:
    """Every `util` call goes to `handler(action, ctx)`; a dict it returns is the observation,
    anything else the call's stdout."""
    def dispatch(action, ctx):
        out = handler(action, ctx)
        return out if isinstance(out, dict) else util_result(action, str(out or "ran"))

    monkeypatch.setitem(executor.DISPATCH, "util", dispatch)


def join_background() -> None:
    """Wait until every backgrounded call's thread has ended, which is what the engine reads as
    landed — so the next turn boundary delivers all of them."""
    for thread in threading.enumerate():
        if thread.name.startswith(BACKGROUND_THREAD_PREFIX):
            thread.join(STUCK_S)
            assert not thread.is_alive(), f"{thread.name} never landed"


def observations(events: list[dict]) -> list[dict]:
    """Every observation event, in order."""
    return [e for e in events if e["type"] == "observation"]


def started(events: list[dict]) -> list[dict]:
    """What each backgrounded call's starting turn was told."""
    return [e["payload"] for e in observations(events) if e["payload"].get("started")]


def ends(events: list[dict]) -> list[dict]:
    """The later record of each backgrounded call: delivered, unread, abandoned or cancelled."""
    return [e["payload"] for e in observations(events)
            if e["payload"].get("background") and not e["payload"].get("started")]
