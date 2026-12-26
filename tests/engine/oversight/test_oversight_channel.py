"""Oversight is a MODE of a child run and a CHANNEL into the run it judges. The channel reaches a
run in flight, and is never the person speaking: a supervisor must not stand in for consent."""

from __future__ import annotations

import pytest

from rsched.engine.children import child
from rsched.engine.loop.feeds import child_finished_message
from rsched.engine.observations.render import format_observation
from rsched.messages import channels


def test_every_mode_has_both_its_names():
    """A mode missing from one table reads as a plain child run there, which is also what an
    unknown one falls back to."""
    assert set(child.MODE_NOUN) == set(child.MODE_SHORT)
    assert child.OVERSIGHT in child.MODE_NOUN
    assert child.mode_noun("not-a-mode") == "child run"
    assert child.mode_short(child.OVERSIGHT) != child.mode_short("not-a-mode") == "child"


def test_the_oversight_mode_says_supervision():
    """Its authority is inverted, so a parent must not read it as work that was handed out."""
    noun = child.mode_noun(child.OVERSIGHT).lower()
    assert "oversight" in noun or "supervis" in noun


@pytest.mark.parametrize("mode", child.MODE_NOUN)
def test_one_exit_has_one_headline_whichever_path_reports_it(mode):
    """The turn boundary and a `wait` race to announce a child's end, so a parent must not read
    two sentences for one event. The boundary's adds the pattern, which a wait does not carry
    (D246)."""
    exit_ = {"mode": mode, "n": 2, "label": "w", "status": "ok", "turns": 5}
    waited = format_observation({"kind": "wait", "timed_out": False,
                                 "finished": [{**exit_, "summary": "s"}]})
    hooked = child_finished_message(**exit_, workflow="general-task", summary="s", collected=())
    shared = child.finished_headline(**exit_)
    named = child.finished_headline(**exit_, workflow="general-task")
    assert shared.startswith(f"CHILD RUN FINISHED ({child.mode_noun(mode)})")
    assert shared in waited and named in hooked
    assert named == shared.replace("(status", "(pattern general-task, status")


def test_the_channel_reaches_a_run_in_flight():
    """A directive that waited for the next run would arrive after the drift it corrects."""
    assert "oversight" in channels.VIAS
    assert "oversight" in channels.LIVE_MESSAGE_VIAS


def test_the_channel_is_never_the_person_speaking():
    """What counts as a person's word gates consent, and a resumed leg takes only that at boot, so
    a stale directive does not come back with it."""
    assert "oversight" in channels.MACHINE_VIAS
    assert channels.user_authored("oversight") is False
    assert "oversight" not in channels.USER_MESSAGE_VIAS
