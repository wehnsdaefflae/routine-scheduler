"""`canon` renders an action as the one line everything matches against: a reminder's regex, a
rule's relevance trigger, a health row's specimen. A kind whose identifying field were missing
from it would render as its bare name, and every pattern written for what the turn addressed
would match nothing."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from helpers import reminder
from rsched.core.actionkinds import KINDS
from rsched.engine.actions import kindaliases
from rsched.engine.actions.canon import brief_value, canon


def test_canon_renders_each_form_the_spec_defines():
    # a util is its NAME and its ARGUMENTS — `util:fs-ops` alone cannot tell `mv` from `rm`,
    # which is the whole reason the arguments are in the match target
    assert canon({"kind": "util", "name": "fs-ops", "args": ["mv", "a", "b"]}) == "util:fs-ops mv a b"
    assert canon({"kind": "util", "name": "codemap"}) == "util:codemap"
    # the command IS the action, so a `command=` label would add nothing
    assert canon({"kind": "shell", "command": "rm -rf build/"}) == "shell: rm -rf build/"
    # read_file carries a LIST, not the singular field its BRIEF_FIELD entry names
    assert canon({"kind": "read_file", "paths": ["a.md", "b.md"]}) == "read_file paths=a.md,b.md"
    assert canon({"kind": "read_file", "path": "one.md"}) == "read_file path=one.md"
    # …and so does view_image, which renders a bare `view_image` without it — a reminder about
    # looking at a file could not see which files a multi-image call looked at
    assert canon({"kind": "view_image", "paths": ["a.png", "b.pdf"]}) == \
        "view_image paths=a.png,b.pdf"
    assert canon({"kind": "view_image", "path": "a.png"}) == "view_image path=a.png"
    # every other kind names its field, so the string says what it is
    assert canon({"kind": "write_file", "path": "state/x.json"}) == "write_file path=state/x.json"
    assert canon({"kind": "edit_file", "path": "src/auth.py"}) == "edit_file path=src/auth.py"
    # a kind with no identifying field is just itself, never a dangling "kind ="
    assert canon({"kind": "wait"}) == "wait"
    assert canon({"kind": "finish", "status": ""}) == "finish"
    assert canon({}) == "?"


def test_canon_is_untruncated_so_a_regex_sees_the_whole_action():
    """A caller needing a width applies its own. Matching a pre-truncated string would silently
    change what a regex can see as an action's arguments grow — the match target must not move
    under the reminders written against it."""
    long_args = ["--flag=" + "x" * 300]
    assert canon({"kind": "util", "name": "u", "args": long_args}).endswith("x" * 300)


def test_canon_covers_every_action_kind_without_raising():
    """A kind missing from `BRIEF_FIELD` degrades to its bare name instead of raising."""
    for kind in KINDS:
        out = canon({"kind": kind})
        assert out and out.startswith(kind if kind not in ("util", "shell") else kind[:4])


def test_brief_value_is_the_field_value_alone():
    """The turn-recording sites store the kind separately, so they want the value only."""
    assert brief_value({"kind": "util", "name": "codemap", "args": ["--json"]}) == "codemap"
    assert brief_value({"kind": "write_file", "path": "a.json"}) == "a.json"
    assert brief_value({"kind": "wait"}) == ""
    assert brief_value({}) == ""


def test_the_note_stamp_names_the_target_of_every_kind(tmp_path):
    """The stamp is the canonical form, so a kind whose identifying field is neither a name nor a
    path — llm, ask_user, report, shell — still says what it acted on."""
    from rsched.engine.memory import notes

    ctx = SimpleNamespace(run_ts="ts", turn=1, phase="", job_dir=None,
                          routine=SimpleNamespace(dir=tmp_path))
    notes.capture(ctx, {"kind": "shell", "command": "make test", "note": "n"})
    notes.capture(ctx, {"kind": "report", "title": "the queue never read its box", "note": "n"})
    filed = (tmp_path / "state" / notes.NOTES_FILE).read_text(encoding="utf-8")
    assert "· shell: make test] n\n" in filed
    assert "· report title=the queue never read its box] n\n" in filed


def test_a_batched_ask_user_is_identified_by_its_first_question() -> None:
    line = canon({"kind": "ask_user",
                  "questions": [{"question": "Which domain?"}, {"question": "Which budget?"}]})
    assert line != "ask_user", "a batch rendered as the bare kind matches no `^ask_user ` pattern"
    assert line.startswith("ask_user ")
    assert "Which domain?" in line
    assert "+1 more" in line


def test_a_single_ask_user_still_renders_by_its_question() -> None:
    assert canon({"kind": "ask_user", "question": "Which domain?"}) == (
        "ask_user question=Which domain?")


def test_a_memory_read_search_is_identified_by_its_search_words() -> None:
    line = canon({"kind": "memory_read", "args": ["scratch", "permission"]})
    assert line != "memory_read", "a search as the bare kind matches no `^memory_read ` pattern"
    assert "scratch" in line
    assert "permission" in line


def test_a_memory_read_by_name_is_unchanged() -> None:
    assert canon({"kind": "memory_read", "name": "sandbox-jails"}) == (
        "memory_read name=sandbox-jails")


def test_the_refused_both_fields_form_shows_both() -> None:
    """A `memory_read` carrying `name` AND `args` is refused by the engine, and the specimen has
    to show the `args` the refusal is about or the health row contradicts its own message."""
    line = canon({"kind": "memory_read", "name": "index", "args": ["scratch", "permission"]})
    assert "index" in line
    assert "scratch" in line


def test_a_kind_with_no_identifying_field_at_all_is_still_just_itself() -> None:
    assert canon({"kind": "children"}) == "children"
    assert canon({"kind": "do_nothing"}) == "do_nothing"


def test_an_alias_kind_is_rewritten_before_canon_so_it_never_renders_a_list_repr() -> None:
    for kind, name in kindaliases.ALIAS_KINDS.items():
        rewritten = kindaliases.rewrite({"kind": kind, "args": ["one", "two"]})
        assert canon(rewritten) == f"util:{name} one two"
        assert "[" not in canon(rewritten)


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
