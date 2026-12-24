"""Searching INSIDE one `.memory/` note — a `memory_read` carrying both a `name` and `args` (D337). The grammar used to refuse the two fields together, and that refusal was the fleet's most-repeated semantic one (92 rejections, 24 routines, 51 days): what it taught was that the thing cannot be asked for. So the pairing is its own read, answering with the matching lines AND their numbers, which is what makes it a route into the note rather than a substitute for reading it."""

from types import SimpleNamespace

from rsched.engine.actions.actions import validate_action
from rsched.engine.memory import notegrep
from rsched.engine.memory.memops import do_memory_read
from rsched.engine.observations.observations import format_observation

_NOTE = """# the portal's quirks
the login form posts to /auth/v2 and ignores the csrf token
the export button is disabled until a filter is chosen
a TIMEOUT here means the session lapsed, never that the host is down
the csrf token is only checked on the second post
"""


def _ctx(tmp_path, body=_NOTE, name="portal-quirks"):
    mem = tmp_path / ".memory"
    mem.mkdir(parents=True, exist_ok=True)
    (mem / f"{name}.md").write_text(body, encoding="utf-8")
    return SimpleNamespace(routine=SimpleNamespace(dir=tmp_path), run_ts="20261210-140001",
                           run_dir=tmp_path / "runs" / "20261210-140001",
                           turn=1, notes_read=set(), server=SimpleNamespace())


def test_a_name_with_args_searches_inside_that_note(tmp_path):
    """The read the grammar refused: both fields, answered with the lines that matched."""
    obs = do_memory_read({"kind": "memory_read", "name": "portal-quirks", "args": ["csrf"]},
                         _ctx(tmp_path))
    assert obs["grep"] == "csrf" and obs["total"] == 2
    assert [m["line"] for m in obs["matches"]] == [2, 5]
    assert "ignores the csrf token" in obs["matches"][0]["text"]


def test_every_match_carries_its_line_number_so_the_run_can_page_on(tmp_path):
    """The line NUMBER is the point — a note too long to read whole is paged from it
    (`start_line`), so a match without one would leave the run exactly where it started."""
    obs = do_memory_read({"kind": "memory_read", "name": "portal-quirks", "args": ["TIMEOUT"]},
                         _ctx(tmp_path))
    text = format_observation(obs)
    assert "4: a TIMEOUT here means the session lapsed" in text
    assert "start_line" in text


def test_the_search_is_by_word_and_case_folded(tmp_path):
    """A run writes the words it remembers, not the case the note used."""
    obs = notegrep.find("n", _ctx(tmp_path).routine.dir / ".memory" / "portal-quirks.md",
                        "timeout session")
    assert obs["total"] == 1 and obs["broadened"] is False and obs["matches"][0]["line"] == 4


def test_no_line_with_all_the_words_broadens_to_any_and_says_so(tmp_path):
    """The same broadening the past-run search does, and said for the same reason: a run must
    never read ANY-matches as ALL-matches."""
    obs = notegrep.find("n", _ctx(tmp_path).routine.dir / ".memory" / "portal-quirks.md",
                        "csrf nonexistentword")
    assert obs["broadened"] is True and obs["total"] == 2
    assert "match ANY of them" in notegrep.render(obs)


def test_a_note_with_no_matching_line_teaches_the_way_on(tmp_path):
    obs = notegrep.find("portal-quirks",
                        _ctx(tmp_path).routine.dir / ".memory" / "portal-quirks.md", "zzz")
    text = notegrep.render(obs)
    assert "no line of this 5-line note matched" in text
    assert "read the note by `name` alone" in text


def test_a_missing_note_is_still_missing_not_an_empty_search(tmp_path):
    """The note's absence outranks the search: a run told "no line matched" would conclude the
    wrong thing about a note it never had."""
    obs = do_memory_read({"kind": "memory_read", "name": "nope", "args": ["csrf"]},
                         _ctx(tmp_path))
    assert obs["missing"] is True and "grep" not in obs


def test_the_index_can_be_searched_the_same_way(tmp_path):
    """The index is the one note a run reads most and the digest clips it, so finding a topic
    in it is exactly the shape this exists for."""
    ctx = _ctx(tmp_path)
    (tmp_path / ".memory" / "INDEX.md").write_text(
        "- portal-quirks.md: the portal's login and export quirks\n"
        "- invoice-parsing.md: the invoice parser field mapping\n", encoding="utf-8")
    obs = do_memory_read({"kind": "memory_read", "name": "index", "args": ["invoice"]}, ctx)
    assert obs["total"] == 1 and obs["matches"][0]["line"] == 2


def test_searching_a_note_counts_as_reading_it(tmp_path):
    """What the per-note counter measures is whether the notebook was consulted, and a search
    inside a note consults it — so an unread-note report must not call it unread."""
    ctx = _ctx(tmp_path)
    ctx.run_dir.mkdir(parents=True, exist_ok=True)
    do_memory_read({"kind": "memory_read", "name": "portal-quirks", "args": ["csrf"]}, ctx)
    assert ctx.notes_read == {"portal-quirks"}


def test_args_alone_still_searches_the_past_runs(tmp_path):
    """The pairing must not steal the bare-`args` meaning: with no `name` it is still a search
    of the routine's own past runs."""
    obs = do_memory_read({"kind": "memory_read", "args": ["anything"]}, _ctx(tmp_path))
    assert obs["search"] == "anything" and "grep" not in obs


def test_name_alone_still_reads_the_whole_note(tmp_path):
    obs = do_memory_read({"kind": "memory_read", "name": "portal-quirks"}, _ctx(tmp_path))
    assert obs["lines"] == 5 and "grep" not in obs and "content" in obs


def test_the_grammar_accepts_both_fields_and_refuses_only_neither():
    """The refusal this item reverses, and the one it keeps: a read must ADDRESS something."""
    base = {"say": "s", "kind": "memory_read"}
    assert not validate_action({**base, "name": "x", "args": ["y"]})
    problems = validate_action(base)
    assert any("pass 'name'" in p and "BOTH" in p for p in problems), problems


def test_a_paging_field_with_a_search_is_still_named_as_ignored():
    """A search answers with the lines that matched, so a window onto them is a field that
    would be silently dropped — the one thing worth refusing about the pairing."""
    problems = validate_action({"say": "s", "kind": "memory_read", "name": "x",
                                "args": ["y"], "start_line": 20})
    assert any("no window to page" in p for p in problems), problems


def test_a_search_with_no_words_is_a_search_with_no_words(tmp_path):
    obs = notegrep.find("n", _ctx(tmp_path).routine.dir / ".memory" / "portal-quirks.md", "  ")
    assert "a search needs words" in notegrep.render(obs)


def test_many_matches_are_capped_and_the_remainder_counted(tmp_path):
    """A note's every line matching must not blow the observation — the cap keeps the answer
    bounded and says how many more there are, which is itself the advice to narrow the words."""
    body = "\n".join(f"line {n} mentions the token" for n in range(1, 61)) + "\n"
    obs = notegrep.find("big", _ctx(tmp_path, body=body, name="big").routine.dir
                        / ".memory" / "big.md", "token")
    assert obs["total"] == 60 and len(obs["matches"]) == notegrep.MATCHES_SHOWN
    assert "20 more matching line(s)" in notegrep.render(obs)
