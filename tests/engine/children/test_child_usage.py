"""What a child run spent survives its parent's resume: a collected child's usage is part of the
resumed leg's base, and an orphan's is recovered from its own transcript."""

from __future__ import annotations

import json

from rsched.engine.children.orphans import spend_reached, turns_reached
from rsched.engine.loop.history import prior_usage


def _write(path, events: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for ev in events:
            fh.write(json.dumps(ev) + "\n")


def test_a_child_collected_in_an_earlier_leg_is_in_the_resumed_legs_base():
    """A resumed leg's base is the parent's own turns and every child it had collected."""
    events = [
        {"type": "assistant_action", "usage": {"in": 100, "out": 50}},
        {"type": "child_end", "payload": {"n": 1, "status": "ok",
                                           "usage": {"in": 10, "out": 198793}}},
        {"type": "child_end", "payload": {"n": 2, "status": "ok",
                                           "usage": {"in": 20, "out": 221418}}},
        {"type": "finish", "payload": {"status": "ok"}},
    ]
    assert prior_usage(events) == {"in": 130, "out": 420261}


def test_a_resumed_legs_base_sums_every_event_that_carries_usage():
    """Turns, model-calling observations and compactions each carry usage; an event without
    any adds nothing."""
    events = [
        {"type": "assistant_action", "usage": {"in": 1, "out": 2}},
        {"type": "observation", "payload": {"kind": "llm", "usage": {"in": 4, "out": 8}}},
        {"type": "observation", "payload": {"kind": "decide", "usage": {"in": 16, "out": 32}}},
        {"type": "compaction", "payload": {"usage": {"in": 64, "out": 128}}},
        {"type": "observation", "payload": {"kind": "util"}},          # no usage at all
        {"type": "child_start", "payload": {"n": 1}},                 # no usage at all
    ]
    assert prior_usage(events) == {"in": 85, "out": 170}


def test_a_child_end_with_no_usage_adds_nothing_rather_than_raising():
    """A transcript is read by every later build, so an exit whose usage is empty, absent or
    malformed is inert."""
    events = [
        {"type": "assistant_action", "usage": {"in": 5, "out": 7}},
        {"type": "child_end", "payload": {"n": 1, "status": "aborted", "usage": {}}},
        {"type": "child_end", "payload": {"n": 2, "status": "aborted"}},
        {"type": "child_end", "payload": {"n": 3, "usage": "not a dict"}},
    ]
    assert prior_usage(events) == {"in": 5, "out": 7}


def test_an_orphans_own_transcript_gives_up_its_spend(tmp_path):
    """A dead child's figures come from its OWN transcript, summed by the definition the
    parent uses, so a recovered total cannot mean something different."""
    child = tmp_path / "sub" / "1"
    _write(child / "transcript.jsonl", [
        {"type": "header", "payload": {"label": "builder"}},
        {"type": "assistant_action", "turn": 1, "usage": {"in": 7, "out": 193000}},
        {"type": "observation", "turn": 1, "payload": {"kind": "llm",
                                                       "usage": {"in": 3, "out": 930}}},
        {"type": "observation", "turn": 2, "payload": {"kind": "util"}},
    ])
    assert spend_reached(child) == {"in": 10, "out": 193930}
    assert turns_reached(child) == 2


def test_a_child_that_recorded_nothing_yields_nothing(tmp_path):
    """`{}` means nothing was recorded there: what the disk says, never an estimate."""
    child = tmp_path / "sub" / "2"
    _write(child / "transcript.jsonl", [{"type": "header", "payload": {}}])
    assert spend_reached(child) == {}
    assert turns_reached(child) == 0


def test_a_child_dir_that_is_gone_is_not_an_error(tmp_path):
    """Retention prunes runs, and a resumed leg must boot whatever is left of its tree."""
    assert spend_reached(tmp_path / "sub" / "99") == {}
    assert turns_reached(tmp_path / "sub" / "99") == 0


def test_an_unparseable_line_in_a_childs_transcript_is_skipped(tmp_path):
    child = tmp_path / "sub" / "3"
    child.mkdir(parents=True)
    (child / "transcript.jsonl").write_text(
        '{"type": "assistant_action", "turn": 1, "usage": {"in": 2, "out": 4}}\n'
        "{ this is not json\n"
        '{"type": "assistant_action", "turn": 2, "usage": {"in": 8, "out": 16}}\n',
        encoding="utf-8")
    assert spend_reached(child) == {"in": 10, "out": 20}


def test_a_grandchilds_spend_is_counted_once_through_its_own_parent(tmp_path):
    """A child's transcript carries its OWN children's exits, folded in when they were
    collected, so a recovered total covers the whole subtree and counts it once."""
    child = tmp_path / "sub" / "4"
    _write(child / "transcript.jsonl", [
        {"type": "assistant_action", "turn": 1, "usage": {"in": 1, "out": 2}},
        {"type": "child_end", "payload": {"n": 1, "status": "ok",
                                           "usage": {"in": 100, "out": 200}}},
    ])
    assert spend_reached(child) == {"in": 101, "out": 202}
