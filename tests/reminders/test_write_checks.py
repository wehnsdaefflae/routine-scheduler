"""What the write gate accepts as a reminder: a pattern that can match a rendering some action
really has, on an engine that can run it, and a caution that says something within its cap."""

from __future__ import annotations

import pytest

from helpers import reminder
from rsched.reminders import checks
from rsched.reminders.checks import MAX_DESCRIPTION_CHARS


@pytest.mark.parametrize(("pattern", "fragment"), [
    ("", "non-empty"),
    ("x" * (checks.MAX_REGEX_CHARS + 1), "at most"),
    ("^util:(", "not a valid regular expression"),
    (".*", "matches the EMPTY string"),          # would hold every action ever taken
    ("(a?)*", "matches the EMPTY string"),
])
def test_a_pattern_that_cannot_work_is_refused_saying_why(pattern, fragment):
    """A pattern that is empty, too long, uncompilable or matches the empty string would
    never fire or would hold every action ever taken."""
    problem = checks.regex_problem(pattern)
    assert problem and fragment in problem


def test_the_write_gate_refuses_what_the_match_engine_cannot_compile():
    """The gate compiles on the engine the match runs on, so nothing passes here that cannot
    run there."""
    assert "not a valid regular expression" in str(checks.regex_problem("^util:(", kind="action"))


@pytest.mark.parametrize(("pattern", "fragment"), [
    ("^script name=store", "renders as 'script:<name> <args…>'"),
    ("^shell rm -rf", "renders as 'shell: <command>'"),
    ("^edit_file anchor=x", "renders as 'edit_file path=<value>'"),
    ("^children all", "renders as just 'children'"),
    ("^utl:fs-ops", "no action renders that way"),
])
def test_a_form_no_action_renders_as_is_refused(pattern, fragment):
    """A pattern anchored on a rendering no action produces can never fire, so the write
    gate names the rendering the action does have."""
    problem = checks.regex_problem(pattern)
    assert problem and fragment in problem


@pytest.mark.parametrize("pattern", [
    "^util:fs-ops mv ", "^script:store stage", "^shell: git push", "^write_file path=state/",
    "^read_file paths=a", "^read_file path=a", "^write", "^(util:x|shell: y)", "^finish",
    "^view_image paths=scans/", "^view_image path=scans/",
])
def test_every_rendered_form_passes(pattern):
    assert checks.regex_problem(pattern) is None


@pytest.mark.parametrize(("pattern", "rendered"), [
    (r"^shell.*rm -rf", "shell: rm -rf build/"),
    (r"^util\b", "util:fs-ops mv a b"),
    (r"^util.fs-ops", "util:fs-ops mv a b"),
    (r"^util[: ]fs-ops", "util:fs-ops mv a b"),
    (r"^script\S*store", "script:store stage --note x"),
    (r"^write.*path=state/", "write_file path=state/x.json"),
    (r"^shell\: rm", "shell: rm -rf build/"),
    (r"^utils?:fs-ops", "util:fs-ops mv a b"),
])
def test_a_lead_that_turns_to_regex_syntax_is_the_authors_to_aim(pattern, rendered):
    """Only the literal lead is judged against the renderings: what follows as regex syntax
    is a pattern that fires, and refusing it would turn away its caution."""
    assert checks.regex_problem(pattern) is None
    assert reminder(regex=pattern).matches(rendered)


@pytest.mark.parametrize(("pattern", "fragment"), [
    ("^shell:rm", "renders as 'shell: <command>'"),           # the rendering has the space
    ("^write_file-x", "renders as 'write_file path=<value>'"),
    ("^write-x", "no action renders that way"),
])
def test_a_literal_lead_no_rendering_has_is_refused(pattern, fragment):
    problem = checks.regex_problem(pattern)
    assert problem and fragment in problem


def test_a_non_action_kind_is_not_held_to_the_canonical_action_forms():
    """An observation or a `say` is not an action string, so the rendering check does not
    apply to a pattern aimed at one."""
    assert checks.regex_problem("^util fs-ops", kind="action")
    assert checks.regex_problem("^util fs-ops", kind="result") is None


@pytest.mark.parametrize("kind", ["action", "result", "prose", "turn:first", "turn:finish",
                                  "turn:question", "turn:answer", "turn:error"])
def test_every_declared_kind_passes_the_write_gate(kind):
    assert checks.kind_problem(kind) is None


@pytest.mark.parametrize("kind", ["", "observation", "turn", "turn:middle", "Action", 7])
def test_an_undeclared_kind_is_refused_with_the_list(kind):
    problem = checks.kind_problem(kind)
    assert problem and "remind.kind" in problem


@pytest.mark.parametrize("text", [None, "", "   ", 42])
def test_a_description_that_says_nothing_is_refused(text):
    """The caution is what the hold shows, so an empty one is useless at the only moment it
    exists for."""
    problem = checks.description_problem(text)
    assert problem and "what the consequence IS" in problem


def test_a_description_at_the_cap_passes():
    assert checks.description_problem("x" * checks.MAX_DESCRIPTION_CHARS) is None


def test_an_over_long_description_is_refused_with_its_overflow_shown():
    """A stored record past the cap is refused naming its length, the cap and the very text
    to remove, so its author can act on the refusal."""
    tail = "and this last sentence is the part that must go."
    text = "y" * checks.MAX_DESCRIPTION_CHARS + tail
    problem = checks.description_problem(text)
    assert problem
    assert f"is {len(text)} characters" in problem
    assert f"at most {checks.MAX_DESCRIPTION_CHARS}" in problem
    assert f"Cut {len(tail)} characters" in problem
    assert tail in problem                      # the author can see exactly what to remove


def test_one_character_over_the_cap_is_counted_in_the_singular():
    problem = checks.description_problem("z" * (checks.MAX_DESCRIPTION_CHARS + 1))
    assert problem and "Cut 1 character:" in problem


def test_the_cap_binds_a_record_and_not_an_action():
    """The library linter reads records and has no turn to save; an action's own over-long
    text is judged with `cap=False` and clipped."""
    problem = checks.description_problem("y" * (MAX_DESCRIPTION_CHARS + 50))
    assert problem and f"at most {MAX_DESCRIPTION_CHARS}" in problem
    assert checks.description_problem("y" * (MAX_DESCRIPTION_CHARS + 50), cap=False) is None


def test_an_over_long_description_is_clipped_to_the_cap():
    clipped = checks.clip_description("y" * (MAX_DESCRIPTION_CHARS + 50))
    assert len(clipped) == MAX_DESCRIPTION_CHARS
    assert clipped == "y" * MAX_DESCRIPTION_CHARS


def test_a_description_within_the_cap_is_stored_unchanged():
    assert checks.clip_description("a short caution") == "a short caution"
    assert checks.clip_notice("a short caution") == ""
    assert checks.clip_notice("x" * MAX_DESCRIPTION_CHARS) == ""


def test_the_clip_notice_quotes_the_tail_that_did_not_reach_the_store():
    """The author keeps its turn, so the notice is the only place it learns which sentence
    the store does not hold."""
    tail = "and THIS last sentence is the part that gets cut."
    notice = checks.clip_notice("y" * MAX_DESCRIPTION_CHARS + tail)
    assert f"{MAX_DESCRIPTION_CHARS + len(tail)} characters" in notice
    assert f"kept the first {MAX_DESCRIPTION_CHARS}" in notice
    assert tail in notice
    assert f"other {len(tail)} characters" in notice
    assert "not refused" in notice
