"""A `memory_read` with a `name` and `args` searches INSIDE that note, answering with the matching
lines and their numbers: a route into a long note, which is paged from a number. With `args` alone
it searches the past runs, and with `name` alone it reads the note (D337)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.engine.actions.validate import validate_action
from rsched.engine.memory import notegrep
from rsched.engine.memory.notebook import do_memory_read
from rsched.engine.observations.render import format_observation

_NOTE = """# the portal's quirks
the login form posts to /auth/v2 and ignores the csrf token
the export button is disabled until a filter is chosen
a TIMEOUT here means the session lapsed, never that the host is down
the csrf token is only checked on the second post
"""


@pytest.fixture
def ctx(tmp_path):
    """A routine holding one note, `quirks`."""
    run_dir = tmp_path / "runs" / "20261210-140001"
    run_dir.mkdir(parents=True)
    (tmp_path / ".memory").mkdir()
    (tmp_path / ".memory" / "quirks.md").write_text(_NOTE, encoding="utf-8")
    return SimpleNamespace(routine=SimpleNamespace(dir=tmp_path), run_ts=run_dir.name,
                           run_dir=run_dir, turn=1, notes_read=set(), server=SimpleNamespace())


def _read(ctx, **fields):
    return do_memory_read({"kind": "memory_read", **fields}, ctx)


def test_a_search_answers_with_the_matching_lines_and_their_numbers(ctx):
    """The number is what the run pages on from. A search consults the note, so it counts as a
    read of it."""
    obs = _read(ctx, name="quirks", args=["csrf"])
    assert obs["grep"] == "csrf" and obs["total"] == 2
    assert [m["line"] for m in obs["matches"]] == [2, 5]
    text = format_observation(obs)
    assert "2: the login form posts to /auth/v2 and ignores the csrf token" in text
    assert "start_line" in text
    assert ctx.notes_read == {"quirks"}


@pytest.mark.parametrize(("words", "lines", "broadened", "said"), [
    (["timeout", "session"], [4], False, "4: a TIMEOUT"),
    (["csrf", "nonexistentword"], [2, 5], True, "match ANY of them"),
    (["zzz"], [], None, "no line of this 5-line note matched"),
    (["  "], None, None, "a search needs words"),
], ids=["every word, in any case", "broadened to any word", "nothing", "no words"])
def test_the_search_is_by_word_and_says_when_it_broadened(ctx, words, lines, broadened, said):
    """A run must never take ANY-matches for ALL-matches, and one that found nothing is told the
    way on."""
    obs = _read(ctx, name="quirks", args=words)
    if lines is not None:
        assert [m["line"] for m in obs["matches"]] == lines
    if broadened is not None:
        assert obs["broadened"] is broadened
    text = notegrep.render(obs)
    assert said in text
    assert ("read the note by `name` alone" in text) is (lines == [])


def test_the_index_is_searched_the_same_way(ctx):
    """It is the note a run reads most, and the digest clips it."""
    (ctx.routine.dir / ".memory" / "INDEX.md").write_text(
        "- quirks.md: the portal's login\n- invoices.md: the invoice parser\n", encoding="utf-8")
    obs = _read(ctx, name="index", args=["invoice"])
    assert [m["line"] for m in obs["matches"]] == [2]


def test_many_matches_are_capped_and_the_rest_counted(ctx):
    """The count is itself the advice to narrow the words."""
    (ctx.routine.dir / ".memory" / "big.md").write_text(
        "".join(f"line {n} mentions the token\n" for n in range(60)), encoding="utf-8")
    obs = _read(ctx, name="big", args=["token"])
    assert obs["total"] == 60 and len(obs["matches"]) == notegrep.MATCHES_SHOWN
    assert f"{60 - notegrep.MATCHES_SHOWN} more matching line(s)" in notegrep.render(obs)


def test_a_missing_note_is_missing_whatever_was_searched_for(ctx):
    """"No line matched" would say something about a note that is not there."""
    obs = _read(ctx, name="nope", args=["csrf"])
    assert obs["missing"] is True and "grep" not in obs


def test_either_field_alone_keeps_its_own_meaning(ctx):
    """The pairing takes nothing from the two reads it is made of."""
    past = _read(ctx, args=["anything"])
    assert past["search"] == "anything" and "grep" not in past
    whole = _read(ctx, name="quirks")
    assert whole["lines"] == 5 and "content" in whole and "grep" not in whole


@pytest.mark.parametrize(("fields", "problem"), [
    ({"name": "x"}, None), ({"args": ["y"]}, None), ({"name": "x", "args": ["y"]}, None),
    ({"name": "x", "start_line": 20}, None),
    ({}, "pass 'name'"),
    ({"args": ["y"], "start_line": 20}, "no window to page"),
    ({"name": "x", "args": ["y"], "start_line": 20}, "no window to page"),
], ids=["a note", "past runs", "inside a note", "a page", "nothing", "a paged past-run search",
        "a paged note search"])
def test_the_grammar_refuses_a_read_that_addresses_nothing_and_a_paged_search(fields, problem):
    """A search has no window, so a paging field would be dropped silently. The empty read is
    taught the pairing too."""
    problems = validate_action({"say": "s", "kind": "memory_read", **fields})
    if problem is None:
        assert problems == []
    else:
        assert any(problem in p for p in problems)
        assert fields or any("BOTH" in p for p in problems)
