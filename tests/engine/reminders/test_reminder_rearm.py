"""A spent reminder hold is RE-ARMED when the held action RUNS and when a compaction elides the
middle of the context (F1026): the caution holds every action it matches, and the elision drops
the caution with the conversation. A rule hold, keyed on its action string, stays spent; live
and resumed legs agree."""

from __future__ import annotations

from types import SimpleNamespace

from rsched.engine.loop import hold

KEY = hold.reminder_key("rem-1", "x")


def _loop():
    loop = SimpleNamespace()
    hold.configure(loop)
    hold.mark_held(loop, "reminder", KEY)
    hold.mark_held(loop, "rule", "shell: pytest")
    return loop


def test_an_elision_re_arms_reminder_holds_and_leaves_rule_holds_spent():
    loop = _loop()
    hold.after_compaction(loop, {"elided_messages": 40, "digest_chars": 900})
    assert not hold.held_before(loop, "reminder", KEY), "the caution left context with it"
    assert hold.held_before(loop, "rule", "shell: pytest")


def test_a_compaction_that_elides_nothing_new_re_arms_nothing():
    """The background archive landing, a clamp and a window correction all record `compaction`
    but drop no message the run had not already lost, so none of them re-arms a hold."""
    for payload in ({"background": True, "history_files": 3},
                    {"background": True, "archival_abandoned": True, "elided_messages": 40},
                    {"clamp": {"trimmed": 2}},
                    {"window_guard": {"corrected_tokens": 100_000}}):
        loop = _loop()
        hold.after_compaction(loop, payload)
        assert hold.held_before(loop, "reminder", KEY), payload


def test_a_resumed_leg_rebuilds_the_re_arm_from_the_transcript():
    held = {"type": "observation", "payload": {"kind": "reminder_hold", "action": "x",
                                               "reminders": [{"id": "rem-1"}]}}
    elided = {"type": "compaction", "payload": {"elided_messages": 40}}
    loop = SimpleNamespace()
    hold.rebuild(loop, [held, elided])
    assert not hold.held_before(loop, "reminder", KEY)
    hold.rebuild(loop, [elided, held])
    assert hold.held_before(loop, "reminder", KEY), "a hold AFTER the elision stays spent"


def test_an_action_that_ran_re_arms_its_reminders_and_only_its_own():
    """The re-emit that runs is the confirmation it was owed; after it, the next matching action
    is held again. A reminder spent on a DIFFERENT action string stays spent until that one
    runs, and a rule hold is untouched."""
    loop = _loop()
    ran = hold.reminder_key("rem-1", "write_file path=y")
    hold.mark_held(loop, "reminder", ran)
    hold.rearm(loop, {"kind": "write_file", "path": "y"})
    assert not hold.held_before(loop, "reminder", ran), "the next write to y is held again"
    assert hold.held_before(loop, "reminder", KEY) and hold.held_before(loop, "rule", "shell: pytest")
    hold.rearm(loop, {"kind": "read_file", "path": "x"})
    assert hold.held_before(loop, "reminder", KEY), "an unrelated action re-arms nothing"


def test_a_resumed_leg_replays_the_re_arm_an_action_that_ran_made():
    held = {"type": "observation", "payload": {"kind": "reminder_hold", "action": "x",
                                               "reminders": [{"id": "rem-1"}]}}
    action = {"type": "assistant_action", "payload": {"kind": "x"}}
    ran = {"type": "observation", "payload": {"kind": "x"}}
    loop = SimpleNamespace()
    hold.rebuild(loop, [action, held, action, ran])
    assert not hold.held_before(loop, "reminder", KEY), "the re-emit ran, so it is re-armed"
    hold.rebuild(loop, [action, ran, action, held])
    assert hold.held_before(loop, "reminder", KEY)
