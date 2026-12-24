"""The finish rung for a browser tab this run opened and never closed, through the real gate."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

from helpers import run_context, server_config
from rsched.engine.finish import finish_rungs, finishgate, opentabs
from scripted_endpoint import NULL_VERDICT

TS = "20260101-000000"
RUN_EPOCH = datetime.strptime(TS, "%Y%m%d-%H%M%S").replace(tzinfo=UTC).timestamp()


def _ctx(routine_dir, tmp_path, ts: str = TS):
    return run_context(routine_dir, ts,
                       server=server_config(libraries_home=tmp_path / "libraries"))


def _loop(ctx, **over):
    """Every loop attribute the finish path reads, in one place — as `test_exit_checks._loop`."""
    fields = {"ctx": ctx, "messages": [], "_challenged": set(), "executed_actions": 3,
              "executed_kinds": {"util"}, "_finish_reserved": False,
              "reminder_asked_back": False, "leg_after_authored": False, "final_summary": "",
              "revise_leg": False, "assists": [], "assists_fired": set(),
              "assist_finish_deferred": False, "assist_owed": [], "assist_undo_found": False,
              "assist_undo_points": [], "assist_user_replies": [], "_tabs_asked": False,
              "_finish_run": lambda *a, **k: "finished"}
    return SimpleNamespace(**(fields | over))


def _handle(routine_dir, name: str, **over) -> None:
    """One session handle as the browser util writes it, beside the run."""
    state = routine_dir / "state"
    state.mkdir(exist_ok=True)
    sess = {"cdp": "http://b:9222", "host": "b", "port": 9222, "external": True,
            "tab": "T1", "owned_tab": "T1", "name": name, "started": RUN_EPOCH + 10}
    (state / f"browser-session-{name}.json").write_text(json.dumps(sess | over),
                                                        encoding="utf-8")


def _finish():
    return {"kind": "finish", "status": "ok", "summary": f"A short summary.\n{NULL_VERDICT}"}


# ---- what counts as an open tab -------------------------------------------------------------


def test_a_session_this_run_attached_and_never_stopped_is_open(make_routine, tmp_path):
    d = make_routine(slug="opentabs-live")
    _handle(d, "research")
    assert opentabs.open_sessions(_ctx(d, tmp_path)) == ["research"]


def test_a_handle_an_earlier_run_left_behind_is_not_this_runs_tab(make_routine, tmp_path):
    """The fleet carries dozens of stale handles; a run answers only for the tabs IT opened, so
    the handle's own `started` is read against this run's start.
    """
    d = make_routine(slug="opentabs-stale")
    _handle(d, "yesterday", started=RUN_EPOCH - 90_000)
    assert opentabs.open_sessions(_ctx(d, tmp_path)) == []


def test_an_adopted_or_legacy_handle_is_left_alone(make_routine, tmp_path):
    """`owned_tab` is set once at attach and never repointed by an adopt — a handle without it
    points at a tab this run did not make (a person's, or one predating the field), and the
    util's own `stop` leaves those open for the same reason.
    """
    d = make_routine(slug="opentabs-adopted")
    _handle(d, "adopted", owned_tab=None)
    assert opentabs.open_sessions(_ctx(d, tmp_path)) == []


def test_an_unreadable_handle_costs_no_finish(make_routine, tmp_path):
    """Fail-safe in one direction: a broken handle yields no session, so a corrupt file can
    never hold a run's ending hostage.
    """
    d = make_routine(slug="opentabs-broken")
    (d / "state").mkdir(exist_ok=True)
    (d / "state" / "browser-session-x.json").write_text("{not json", encoding="utf-8")
    assert opentabs.open_sessions(_ctx(d, tmp_path)) == []


def test_every_named_session_is_answered_for(make_routine, tmp_path):
    """A session is namespaced by `--name`, each with its own handle: three attaches owe three
    stops, which a count of bare `attach`/`stop` verbs would hide.
    """
    d = make_routine(slug="opentabs-many")
    for name in ("one", "two", "three"):
        _handle(d, name)
    assert opentabs.open_sessions(_ctx(d, tmp_path)) == ["one", "three", "two"]


# ---- the gate actually asks it ----------------------------------------------------------------


def test_the_gate_defers_a_finish_that_leaves_a_tab_open(make_routine, tmp_path):
    """Driven through the REAL `check_finish`: a predicate proven alone would not show that the
    ladder ever reaches it, which is the gap a mypy-only proof leaves.
    """
    d = make_routine(slug="opentabs-gate")
    _handle(d, "research")
    ctx, action = _ctx(d, tmp_path), _finish()
    loop = _loop(ctx)
    assert finishgate.check_finish(loop, action, ctx) is None   # deferred
    said = loop.messages[-1]["content"]
    assert "research" in said and "browser-session stop" in said
    assert loop._tabs_asked is True


def test_the_finish_stands_once_the_tab_is_closed(make_routine, tmp_path):
    """No handle, no deferral — the ordinary ending stays ordinary."""
    d = make_routine(slug="opentabs-clean")
    ctx = _ctx(d, tmp_path)
    assert finishgate.check_finish(_loop(ctx), _finish(), ctx) == "finished"


def test_the_rung_asks_at_most_once_so_it_cannot_trap_a_run(make_routine, tmp_path):
    """`stop` needs the browser to be reachable; if it is not, the run must still be able to
    end. One ask per guard scope is what guarantees that.
    """
    d = make_routine(slug="opentabs-once")
    _handle(d, "research")
    ctx = _ctx(d, tmp_path)
    loop = _loop(ctx)
    assert finishgate.check_finish(loop, _finish(), ctx) is None    # asked
    assert finishgate.check_finish(loop, _finish(), ctx) == "finished"   # never twice


def test_a_resumed_leg_does_not_ask_again(make_routine, tmp_path):
    """The once-budget is rebuilt from the deferral's own observation, like every guard in
    `engine/loop/guardscope.py` — a resume that re-asked would spend the turn twice.
    """
    loop = SimpleNamespace()
    opentabs.configure(loop)
    assert loop._tabs_asked is False
    opentabs.rebuild(loop, [{"type": "observation",
                             "payload": {"kind": "finish", opentabs.KEY: ["research"]}}])
    assert loop._tabs_asked is True


def test_the_rung_is_declared_in_the_ladder():
    """The console and `measures/frictions.py` read the deferral key off this declaration, so a
    rung deferring under a key the ladder does not carry is counted as another rung.
    """
    assert opentabs.KEY in finish_rungs.RUNG_KEYS
    rung = finish_rungs.RUNG_BY_KEY[opentabs.KEY]
    assert rung.once is True and rung.top_level_only is True
    assert finish_rungs.eligible(_loop_stub(), SimpleNamespace(depth=0), opentabs.KEY) is True
    assert finish_rungs.eligible(_loop_stub(), SimpleNamespace(depth=1), opentabs.KEY) is False


def _loop_stub():
    return SimpleNamespace(_finish_reserved=False, revise_leg=False)
