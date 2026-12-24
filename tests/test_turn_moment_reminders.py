"""The `turn:*` reminder moments, driven through a real run and pinned against the replay's
second reading of the same vocabulary."""

from __future__ import annotations

from types import SimpleNamespace

from helpers import prompt_text, seed_local_reminders, server_for, set_capabilities
from rsched.engine.loop.runtime import run_routine
from rsched.engine.reminders import remind
from rsched.hooks.model import TURN_MOMENTS
from rsched.readmodels import gatereplay
from rsched.reminders import reminders as store
from scripted_endpoint import finish, write_file

TS = "20260911-100000"


def _rem(rid: str, kind: str, regex: str, desc: str) -> store.Reminder:
    return store.Reminder(id=rid, regex=regex, description=desc, scope="local", kind=kind,
                          created_run="r:1", stats=store.blank_stats())


def _loop(turn: int, *, user_reply: bool = False) -> SimpleNamespace:
    """The three loop fields `_turn_moments` reads, and nothing else."""
    return SimpleNamespace(ctx=SimpleNamespace(turn=turn, user_replies=1 if user_reply else 0),
                           reminder_user_replies=0)


def test_a_turn_first_reminder_fires_on_the_opening_observation_and_no_later_one(
        make_routine, scripted):
    """The layer end to end: a stored `turn:first` reminder reaches the model on the tail of the
    FIRST turn's observation, counts one fire, and never fires again however many turns follow —
    the moment is a property of the turn, not of what the turn did."""
    d = make_routine(slug="turnmoment")
    set_capabilities(d, reminders="local")
    seed_local_reminders(d, [_rem("rem-first", "turn:first", r"^turn:first",
                                  "the opening turn sets this run's direction")], {})
    ep = scripted([write_file("state/one.txt", content="one"),
                   write_file("state/two.txt", content="two"),
                   finish()])

    status, _run_dir = run_routine(d, server_for(d), run_ts=TS)

    shown = prompt_text(ep)
    assert status == "ok"
    assert shown.count("[REMINDER rem-first") == 1
    assert "on this turn's first turn]" in shown
    # …and it rode the FIRST observation: the caution is shown before the second turn's own
    # observation ever reaches the model.
    assert shown.index("[REMINDER rem-first") < shown.index("state/two.txt")
    assert store.load_local(d)[0][0].stats["fires"] == 1


def test_a_turn_moment_reminder_cannot_hold_the_action_it_rides(make_routine, scripted):
    """A moment describes a turn that has already happened, so its reminder informs and never
    stops the work: the writes both land and the run reaches its finish without a re-emit."""
    d = make_routine(slug="turnmoment2")
    set_capabilities(d, reminders="local")
    seed_local_reminders(d, [_rem("rem-m", "turn:first", r"^turn:first", "rides, never holds")],
                         {})
    ep = scripted([write_file("state/a.txt", content="a"), finish()])

    status, _run_dir = run_routine(d, server_for(d), run_ts=TS)

    assert status == "ok"
    assert (d / "state" / "a.txt").read_text(encoding="utf-8") == "a"
    assert "[REMINDER rem-m" in prompt_text(ep)


def test_the_engine_and_the_replay_read_the_same_moments_from_the_same_turn():
    """Two implementations decide which moments a turn WAS — the engine's `_turn_moments`, which
    fires them, and the replay's `moments`, which re-derives them for a curator — so a case
    either one answers alone is a drift the suite would otherwise carry."""
    ask = {"kind": "ask_user", "question": "which?"}
    plain = {"kind": "util", "name": "x"}
    ok = {"kind": "util", "name": "x", "exit": 0}
    bad = {"kind": "util", "name": "x", "exit": 2}
    cases = [(1, plain, ok, False), (4, plain, ok, False), (4, ask, ok, False),
             (4, plain, bad, False), (4, plain, ok, True), (1, ask, bad, True)]

    for index, action, obs, reply in cases:
        engine_said = [m for m, _text in remind._turn_moments(_loop(index, user_reply=reply),
                                                              action, obs)]
        replayed = gatereplay.moments(gatereplay.Turn(index=index, action=action,
                                                      observation=obs, user_reply=reply))
        assert engine_said == replayed, (index, action, obs, reply)
        assert set(engine_said) <= set(TURN_MOMENTS)


def test_the_answer_moment_fires_once_per_reply_rather_than_once_per_turn():
    """`answer` is the one moment with memory: it is the arrival of a reply, so it fires on the
    turn the watermark moves and stays silent on every later turn until another reply lands."""
    loop = _loop(4, user_reply=True)
    plain = {"kind": "util", "name": "x"}
    ok = {"kind": "util", "name": "x", "exit": 0}

    first = [m for m, _t in remind._turn_moments(loop, plain, ok)]
    again = [m for m, _t in remind._turn_moments(loop, plain, ok)]
    loop.ctx.user_replies = 2
    third = [m for m, _t in remind._turn_moments(loop, plain, ok)]

    assert first == ["answer"] and again == [] and third == ["answer"]
