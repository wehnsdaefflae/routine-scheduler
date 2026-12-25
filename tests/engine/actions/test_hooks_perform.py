"""The `action` PAYLOAD — a hook that PERFORMS one of the engine's own actions at a point."""

from __future__ import annotations

from typing import get_args

import pytest

from rsched.engine.actions import perform as perform_mod
from rsched.engine.assists import points


def test_action_is_in_the_payload_vocabulary():
    """His ruling in one assertion: a hook may perform an action, so the registry says so."""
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
    """A point declares what it WOULD carry whether or not anything fires there yet — otherwise
    each campaign step would have to edit the payload column as well as wire the site, and the
    table would stop being readable as 'what is possible here'.
    """
    for name in ("child-exit", "spawn", "run-end", "restart"):
        assert points.allows(name, "action")
        assert points.POINTS[name].fires


class _Transcript:
    """The sanctioned recorder stub: the real `Transcript.event()` appends to a file, so its
    double keeps the rows in a list the test reads back (`RECORDERS` in
    tests/policy/test_double_conformance.py exempts exactly this attribute, for exactly this reason).
    """

    def __init__(self):
        self.events = []

    def event(self, kind, payload):
        self.events.append((kind, payload))


class _Ctx:
    """A RunContext double that assigns only attributes the real class has — F644's rule, which
    `tests/policy/test_double_conformance.py` enforces and which caught the first version of this file.
    """

    def __init__(self):
        self.transcript = _Transcript()

    def write_status(self):
        pass


class _Loop:
    def __init__(self, allowed=("util",)):
        self.ctx = _Ctx()
        self.allowed_tools = list(allowed)
        # None is `validate_action`'s documented "no grant layer" — the kind gate still applies,
        # which is the half these tests are about. A dict is NOT a stand-in for Grants: it has
        # no `.deny`, and passing one made the call raise instead of refuse.
        self.grants = None
        self.executed_actions = 0


def test_a_point_that_does_not_carry_an_action_refuses_it_and_names_the_ones_that_do():
    loop = _Loop()
    obs = perform_mod.perform(loop, {"say": "x", "kind": "util", "name": "websearch"},
                              point="pre-action", source="rule:some-rule")
    assert "does not carry an `action` payload" in obs["error"]
    assert "run-start" in obs["error"]            # it teaches where it CAN be used
    assert loop.executed_actions == 0             # nothing ran
    assert loop.ctx.transcript.events == []       # and nothing was recorded as having run


def test_an_action_outside_the_firing_routines_capabilities_never_dispatches(monkeypatch):
    """The capability model bounds a hook for free: `validate_action` is the model's own gate,
    so a hook can never do what the routine it fires in may not. Proven by refusing a kind the
    loop's workflow does not allow, with `dispatch_action` monkeypatched to explode if reached.
    """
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


def test_a_performed_action_is_dispatched_recorded_and_grounds_a_finish(monkeypatch):
    """The happy path, and the three things it must leave behind: the observation the action
    produced, a transcript row flagged as a HOOK's action (not the model's, not the user's) and
    naming its point and author, and `executed_actions` incremented so a later model finish is
    grounded exactly as a slash command grounds one.
    """
    from rsched.engine.actions import route

    seen = {}

    def _ok(loop, action, ctx):
        seen["action"] = action
        return {"kind": "util", "exit_code": 0, "stdout": "ok"}

    monkeypatch.setattr(route, "dispatch_action", _ok)
    loop = _Loop()
    obs = perform_mod.perform(loop, {"say": "x", "kind": "util", "name": "websearch"},
                              point="post-action", source="rule:evidence-discipline")
    assert obs["exit_code"] == 0
    assert seen["action"]["name"] == "websearch"
    assert loop.executed_actions == 1
    kind, payload = loop.ctx.transcript.events[-1]
    assert kind == "observation"
    assert payload[perform_mod.OBS_FLAG] is True
    assert payload["point"] == "post-action"
    assert payload["source"] == "rule:evidence-discipline"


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


def test_perform_routes_through_route_and_never_the_executor():
    """The trap `run_user_command`'s docstring carries, asserted on the source: `/util` once
    went straight to `executor.dispatch` and so skipped D39's secret-exposure gate, letting a
    DECLINED secret reach a util the chat ran. A hook is authored, not a decision about
    exposure, so it must take the model's routing table too.
    """
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(perform_mod))
    froms = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    imported = {n.module or "" for n in froms} | {a.name for n in froms for a in n.names}
    assert "route" in imported, "perform must take the model's routing table"
    assert not any("executor" in m for m in imported), (
        "perform imports the executor — that path skips D39's secret-exposure gate")
    called = {ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    assert "route.dispatch_action" in called
    assert not any("executor" in c for c in called)


@pytest.mark.parametrize("point", ["", "nope", "PRE-ACTION"])
def test_an_unknown_point_performs_nothing(point):
    loop = _Loop()
    obs = perform_mod.perform(loop, {"say": "x", "kind": "util", "name": "websearch"},
                              point=point, source="routine:x")
    assert obs["error"]
    assert loop.executed_actions == 0
