"""The rule-assist half of the offline gate replay (D266): every predicate is either replayed
from the transcript or named as unreplayable with its reason, and a replayed one fires where
the live layer would — once per run, a correction at the next boundary but never an engine
note or a resumed leg's arrival, a failure tally reaching two."""

from __future__ import annotations

from rsched.engine.assists.assist_predicates import PREDICATES
from rsched.library.assists import Assist
from rsched.readmodels import gatereplay_assists as ga


def _assist(predicate: str, moment: str) -> Assist:
    return Assist(rule="r", id=predicate, moment=moment, predicate=predicate, payload="line",
                  line="do the thing")


def _act(turn: int, **payload) -> dict:
    return {"type": "assistant_action", "turn": turn, "payload": payload}


def _obs(turn: int, **payload) -> dict:
    return {"type": "observation", "turn": turn, "payload": payload}


FAIL = {"kind": "util", "name": "fetch", "exit": 1, "stdout": "", "stderr": "boom"}


def test_every_predicate_is_replayed_or_says_why_not():
    assert ga.REPLAYED | set(ga.NOT_REPLAYED) == set(PREDICATES)
    assert not ga.REPLAYED & set(ga.NOT_REPLAYED)
    assert set(ga.PARTIAL) <= ga.REPLAYED


def test_a_second_failure_of_one_call_fires_once_and_the_record_says_whether_it_did():
    """The tally reaches two on the second failing observation; a third does not fire again;
    `did` is read from the record's `assists`."""
    a = _assist("repeated-failure", "observation")
    events = [_act(1, kind="util", name="fetch"), _obs(1, **FAIL),
              _act(2, kind="util", name="fetch"), _obs(2, **FAIL, assists=[a.key]),
              _act(3, kind="util", name="fetch"), _obs(3, **FAIL)]
    [row] = ga.replay(events, [a])
    assert (row["would"], row["did"], row["replayed"]) == (2, True, True)


def test_a_correction_fires_at_the_next_boundary_but_an_engine_note_or_a_new_leg_does_not():
    a = _assist("user-corrected", "boundary")
    note = {"type": "user_injection", "payload": {"text": "n", "source": "engine"}}
    said = {"type": "user_injection", "payload": {"text": "no, the other one", "via": "web"}}
    leg = {"type": "user_injection", "payload": {"text": "resumed", "source": "engine",
                                                 "replay": False}}
    quiet = [_act(1, kind="note"), note, _act(2, kind="note"), leg, said, _act(3, kind="note")]
    assert ga.replay(quiet, [a])[0]["would"] is None
    [row] = ga.replay([_act(1, kind="note"), said, _act(2, kind="note")], [a])
    assert row["would"] == 2


def test_an_unreplayable_predicate_is_reported_with_its_reason_and_totals_count_the_diff():
    gone, fell = _assist("uncheckpointed-repo-write", "pre-action"), \
        _assist("child-fell-short", "child-exit")
    events = [_act(1, kind="child"), {"type": "child_end", "payload": {"status": "failed"}}]
    rows = ga.replay(events, [gone, fell])
    assert rows[0]["replayed"] is False and "working tree" in rows[0]["why"]
    assert rows[1]["would"] == 1
    [_, t] = ga.totals([rows])
    assert (t["would"], t["did"], t["gained"], t["lost"]) == (1, 0, 1, 0)
