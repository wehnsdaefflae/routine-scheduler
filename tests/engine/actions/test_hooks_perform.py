"""The engine performs an authored action at a point: under the firing routine's capabilities,
recorded and shown as the rule's own, and never at a point that can change what runs."""

from __future__ import annotations

from types import SimpleNamespace
from typing import get_args

import pytest

from helpers import server_config
from rsched.engine.actions import perform as perform_mod
from rsched.engine.assists import points
from rsched.engine.finish.donothing import grounds_a_finish


def test_action_is_in_the_payload_vocabulary():
    assert "action" in get_args(points.Payload)


def test_no_holding_point_carries_an_action_payload():
    """The rule that decides `ACTION_POINTS`, pinned both ways."""
    for name in points.HOLDING_POINTS:
        assert not points.allows(name, "action"), (
            f"{name!r} can change what runs AND carries an action payload — that is the "
            "third control path HOLDING_POINTS reserves for the operator")
    assert set(points.ACTION_POINTS) == set(points.POINTS) - set(points.HOLDING_POINTS)
    assert points.ACTION_POINTS, "no point carries an action payload at all"


def test_wiring_a_site_never_changes_what_a_point_may_carry():
    """A point declares what it would carry whether or not anything fires there, so the table reads
    as what is possible."""
    for name in ("child-exit", "spawn", "run-end", "restart"):
        assert points.allows(name, "action")
        assert points.POINTS[name].fires


class _Transcript:
    """The recorder double: the real `Transcript.event()` appends to a file, this keeps the rows in
    a list. tests/policy/test_double_conformance.py exempts exactly this attribute."""

    def __init__(self):
        self.events = []

    def event(self, kind, payload):
        self.events.append((kind, payload))


class _Ctx:
    """A RunContext double that assigns only attributes the real class has."""

    def __init__(self):
        self.transcript = _Transcript()
        self.server = server_config()
        self.routine = SimpleNamespace(root_check="off")
        self.granted_once = set()
        self.grants = None
        self.turn = 1

    def write_status(self):
        pass


class _Loop:
    def __init__(self, allowed=("util",)):
        self.ctx = _Ctx()
        self.allowed_tools = list(allowed)
        # no grant layer: the kind gate, the half these tests are about, still applies
        self.grants = None
        self.executed_actions = 0
        self.messages = []
        self.admin_leg = False
        self.ingested = None
        self._finish_reserved = False


@pytest.fixture(autouse=True)
def _no_root_check(monkeypatch):
    """The mode is read off the run's transcript file, which the double has none of."""
    monkeypatch.setattr(perform_mod.rootcheck, "run_mode", lambda _ctx: "off")


def test_a_point_that_does_not_carry_an_action_refuses_it_and_names_the_ones_that_do():
    loop = _Loop()
    obs = perform_mod.perform(loop, {"say": "x", "kind": "util", "name": "websearch"},
                              point="pre-action", source="rule:some-rule")
    assert "does not carry an `action` payload" in obs["error"]
    assert "run-start" in obs["error"]            # it teaches where it CAN be used
    assert loop.executed_actions == 0             # nothing ran
    assert loop.ctx.transcript.events == []       # and nothing was recorded as having run


def test_an_action_outside_the_firing_routines_capabilities_never_dispatches(monkeypatch):
    """`validate_action` is the capability model's own gate, so a hook can never do what the
    routine it fires in may not."""
    from rsched.engine.actions import route

    def _boom(*_a, **_k):
        raise AssertionError("dispatch_action must not be reached for a refused action")

    monkeypatch.setattr(route, "dispatch_action", _boom)
    loop = _Loop(allowed=("read_file",))          # no `util` in this workflow
    obs = perform_mod.perform(loop, {"say": "x", "kind": "util", "name": "websearch"},
                              point="turn-boundary", source="feature:degrade")
    assert obs["kind"] == perform_mod.OBS_FLAG
    assert obs["error"]
    assert loop.executed_actions == 0


def test_a_malformed_action_is_an_observation_not_an_exception():
    loop = _Loop()
    obs = perform_mod.perform(loop, {"kind": "util"},      # no `say` — the schema requires it
                              point="turn-boundary", source="routine:x")
    assert obs["kind"] == perform_mod.OBS_FLAG
    assert obs["error"]


def test_a_performed_action_is_dispatched_recorded_and_grounds_no_finish(monkeypatch):
    """The happy path, and the three things it must leave behind: the observation the action
    produced, a transcript row flagged as a RULE's action (not the model's, not the user's) and
    naming its point and author, and `executed_actions` untouched: a run that did nothing itself
    may not finish on what a rule had the engine do.
    """
    from rsched.engine.actions import route

    seen = {}

    def _ok(loop, action, ctx):
        seen["action"] = action
        return {"kind": "util", "name": action["name"], "exit": 0, "stdout": "ok"}

    monkeypatch.setattr(route, "dispatch_action", _ok)
    loop = _Loop()
    obs = perform_mod.perform(loop, {"say": "x", "kind": "util", "name": "websearch"},
                              point="post-action", source="rule:evidence-discipline")
    assert obs["exit"] == 0
    assert seen["action"]["name"] == "websearch"
    assert loop.executed_actions == 0 and not grounds_a_finish(obs)
    kind, payload = loop.ctx.transcript.events[-1]
    assert kind == "observation"
    mark = payload[perform_mod.OBS_FLAG]
    assert mark["point"] == "post-action"
    assert mark["by"] == "rule:evidence-discipline"
    [message] = loop.messages
    assert message["content"].startswith("RULE ACTION (performed by the engine")


def test_a_dispatch_that_raises_cannot_fail_the_run(monkeypatch):
    """`points.firing`'s rule 2 at the executing end: a hook layer live in every run must not be
    able to break one. The exception becomes the observation.
    """
    from rsched.engine.actions import route

    def _raise(*_a, **_k):
        raise RuntimeError("the util exploded")

    monkeypatch.setattr(route, "dispatch_action", _raise)
    loop = _Loop()
    obs = perform_mod.perform(loop, {"say": "x", "kind": "util", "name": "websearch"},
                              point="turn-boundary", source="routine:x")
    assert "the util exploded" in obs["error"]
    assert loop.executed_actions == 0


@pytest.mark.parametrize("point", ["", "nope", "PRE-ACTION"])
def test_an_unknown_point_performs_nothing(point):
    loop = _Loop()
    obs = perform_mod.perform(loop, {"say": "x", "kind": "util", "name": "websearch"},
                              point=point, source="routine:x")
    assert obs["error"]
    assert loop.executed_actions == 0
