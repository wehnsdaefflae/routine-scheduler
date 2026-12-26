"""A write with several forms carries its FORM in the canonical line (R4031), so a reminder can
guard the destructive one — a whole-note `memory_write` — without holding every edit."""

from __future__ import annotations

import pytest

from helpers import reminder
from rsched.engine.actions.canon import canon


@pytest.mark.parametrize(("action", "line"), [
    ({"kind": "memory_write", "name": "n", "content": "x"}, "memory_write name=n mode=replace"),
    ({"kind": "memory_write", "name": "n", "anchor": "a", "replacement": "b"},
     "memory_write name=n mode=edit"),
    ({"kind": "memory_write", "name": "n", "delete": True}, "memory_write name=n mode=delete"),
    ({"kind": "write_util", "name": "u", "path": "src/u.py"}, "write_util name=u mode=install"),
    ({"kind": "write_util", "name": "u", "content": "print(1)"}, "write_util name=u mode=replace"),
    ({"kind": "write_util", "name": "u", "anchor": "a", "replacement": "b"},
     "write_util name=u mode=edit"),
    ({"kind": "write_file", "path": "p", "content": "c"}, "write_file path=p"),
])
def test_a_modal_write_renders_its_form(action, line):
    assert canon(action) == line


def test_a_caution_on_the_whole_note_form_holds_it_and_not_an_edit():
    caution = reminder(regex=r"^memory_write name=\S+ mode=replace")
    assert caution.matches(canon({"kind": "memory_write", "name": "n", "content": "all"}))
    assert not caution.matches(canon({"kind": "memory_write", "name": "n", "anchor": "a",
                                      "replacement": "b"}))


def test_the_write_gate_names_the_mode_token_when_a_pattern_misses_the_form():
    from rsched.reminders.checks import canon_problem

    assert canon_problem(r"^memory_write name=\S+ mode=replace") is None
    assert "mode=replace|edit|delete|create'" in (canon_problem(r"^memory_write mode=replace") or "")


@pytest.mark.parametrize(("kind", "writes"), [
    ("memory_write", [{"content": "x"}, {"anchor": "a", "replacement": "b"}, {"delete": True},
                      {"content": "x", "creating": True}]),
    ("write_util", [{"content": "x"}, {"anchor": "a", "replacement": "b"}, {"path": "src/u.py"}]),
])
def test_the_write_gate_names_every_mode_the_kind_renders_and_no_other(kind, writes):
    """A form missing from the refusal is one the author cannot learn to match; a form the kind
    never renders is a pattern that would never fire."""
    from rsched.engine.actions import eventmarks, writeform
    from rsched.reminders.checks import canon_problem

    rendered = set()
    for write in writes:
        fields = dict(write)
        action = {"kind": kind, "name": "n", **{k: v for k, v in fields.items() if k != "creating"}}
        if fields.get("creating"):
            action = eventmarks.mark(action, **{writeform.CREATES_KEY: True})
        rendered.add(canon(action).rpartition("mode=")[2])
    said = canon_problem(f"^{kind} mode=") or ""
    offered = said.partition(" mode=")[2].partition("'")[0]
    assert set(offered.split("|")) == rendered
