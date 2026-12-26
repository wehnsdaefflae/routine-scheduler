"""One seam holds an action before it runs, whichever source asks: a reminder, a rule or outside
content's provenance. It stops the model once per send, in that order, each source spends only its
own hold, and what counts as a hold is read from one table."""

from __future__ import annotations

from dataclasses import replace

import pytest

from assist_builders import assist_rule, hold_rule
from helpers import reminder, seed_local_reminders, set_capabilities
from reminder_builders import outside_run
from rsched.engine.assists import assist
from rsched.engine.assists.predicates import PREDICATES
from rsched.engine.loop import hold
from rsched.engine.reminders import layer, provenance
from scripted_endpoint import finish, util

#: The predicate of the one rule moment that holds, made to match the send below.
PREDICATE = "uncheckpointed-repo-write"

FETCH = util("fetcher", ["https://example.org"])
SEND = util("notifier", ["send", "hi"])


def _reminded(d, _server):
    set_capabilities(d, reminders="local")
    seed_local_reminders(d, [reminder("rem-n", "^util:notifier")])


def _ruled(d, server):
    assist_rule(server, "look-first", "pre-action", PREDICATE, "look first")
    hold_rule(d, ["look-first"])


@pytest.fixture
def sends(monkeypatch):
    """The rule's predicate matches every send, so each source has a reason to hold one."""
    monkeypatch.setitem(PREDICATES, PREDICATE, replace(
        PREDICATES[PREDICATE], check=lambda s: s.action.get("name") == "notifier"))


@pytest.mark.usefixtures("sends")
def test_three_sources_hold_one_action_in_turn_and_none_spends_anothers(
        make_routine, scripted, monkeypatch):
    """The model hears one caution per send, reminder then rule then provenance; keyed on the
    bare action, the first would silently spend the other two."""
    def prepare(d, server):
        _reminded(d, server)
        _ruled(d, server)

    _d, obs = outside_run(make_routine, scripted, monkeypatch,
                          [FETCH, SEND, SEND, SEND, SEND, finish()], prepare=prepare)
    assert [o["kind"] for o in obs[:5]] == [
        "util", "reminder_hold", "assist_hold", "provenance_hold", "util"]


@pytest.mark.usefixtures("sends")
@pytest.mark.parametrize(("kind", "prepare", "before"), [
    ("reminder_hold", _reminded, []), ("assist_hold", _ruled, []),
    ("provenance_hold", None, [FETCH])], ids=["reminder", "rule", "provenance"])
def test_every_source_holds_before_the_action_runs(
        make_routine, scripted, monkeypatch, kind, prepare, before):
    """A caution that arrives with the result arrives too late, so the seam is asked before
    dispatch: when the hold is answered, the send has not happened."""
    ran = []

    def run_util(home, name, args, **_kwargs):
        ran.append(name)
        return 0, "ok", ""

    def again():
        held_at.append(list(ran))
        return SEND

    held_at: list[list[str]] = []

    def stubbed(d, server):
        monkeypatch.setattr("rsched.execution.utils_run.run_util", run_util)
        if prepare:
            prepare(d, server)

    _d, obs = outside_run(make_routine, scripted, monkeypatch,
                          [*before, SEND, again, finish()], prepare=stubbed)
    assert [o["kind"] for o in obs[len(before):][:2]] == [kind, "util"]
    assert held_at == [["fetcher"] if before else []]
    assert ran[-1:] == ["notifier"] and ran.count("notifier") == 1


def test_each_hold_kind_names_its_layers_own_source():
    """`is_hold` and the ledger's rebuild read one table, so a kind cannot be recognised by one
    and keyed differently by the other."""
    assert hold.HOLD_SOURCES == {"reminder_hold": layer.SOURCE, "assist_hold": assist.SOURCE,
                                 provenance.KIND: provenance.SOURCE}
    assert all(hold.is_hold({"kind": kind}) for kind in hold.HOLD_SOURCES)
    assert not hold.is_hold({"kind": "util", "exit": 0}) and not hold.is_hold({})
