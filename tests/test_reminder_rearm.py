"""A reminder's once-per-run hold is RE-ARMED when a compaction elides the middle of the context
(F1026): the hold was spent on the premise that its caution stays in context, and the elision
removes it. A rule hold, keyed on its action string, stays spent; live and resumed legs agree."""

from __future__ import annotations

from types import SimpleNamespace

from rsched.engine import hold


def _loop():
    loop = SimpleNamespace()
    hold.configure(loop)
    hold.mark_held(loop, "reminder", "rem-1")
    hold.mark_held(loop, "rule", "shell: pytest")
    return loop


def test_an_elision_re_arms_reminder_holds_and_leaves_rule_holds_spent():
    loop = _loop()
    hold.after_compaction(loop, {"elided_messages": 40, "digest_chars": 900})
    assert not hold.held_before(loop, "reminder", "rem-1"), "the caution left context with it"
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
        assert hold.held_before(loop, "reminder", "rem-1"), payload


def test_a_resumed_leg_rebuilds_the_re_arm_from_the_transcript():
    held = {"type": "observation", "payload": {"kind": "reminder_hold", "action": "x",
                                               "reminders": [{"id": "rem-1"}]}}
    elided = {"type": "compaction", "payload": {"elided_messages": 40}}
    loop = SimpleNamespace()
    hold.rebuild(loop, [held, elided])
    assert not hold.held_before(loop, "reminder", "rem-1")
    hold.rebuild(loop, [elided, held])
    assert hold.held_before(loop, "reminder", "rem-1"), "a hold AFTER the elision stays spent"
