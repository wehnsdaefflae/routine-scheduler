"""`memory_read` and `memory_write` over the routine's `.memory/` notes. The engine keeps INDEX.md:
one line per note, in step with every write, edit and delete, and no run may write it. A note over
the advised size is written and told so, since a refusal would only make a run trim against it; and
a long note is read in windows, so the text an edit must quote is always reachable."""

from __future__ import annotations

import pytest

from helpers import run_context, server_config
from rsched.engine.actions import executor
from rsched.engine.actions.validate import validate_action
from rsched.engine.files.readwindow import MAX_LINES
from rsched.engine.memory.notebook import MEMORY_NOTE_ADVISED_LINES
from rsched.engine.observations.render import format_observation
from rsched.engine.observations.truncation import OBS_CAP_CHARS


@pytest.fixture
def ctx(make_routine, tmp_path):
    return run_context(make_routine(slug="notebook"), "20260712-070000",
                       server=server_config(libraries_home=tmp_path / "libraries"))


def _write(ctx, name, content, about):
    return executor.dispatch({"kind": "memory_write", "name": name, "content": content,
                              "about": about}, ctx)


def _edit(ctx, name, anchor, replacement, **extra):
    return executor.dispatch({"kind": "memory_write", "name": name, "anchor": anchor,
                              "replacement": replacement, **extra}, ctx)


def _delete(ctx, name):
    return executor.dispatch({"kind": "memory_write", "name": name, "delete": True}, ctx)


def _read(ctx, name, **window):
    return executor.dispatch({"kind": "memory_read", "name": name, **window}, ctx)


def _on_disk(ctx, name):
    return (ctx.routine.dir / ".memory" / name).read_text(encoding="utf-8")


# --- the index follows the notes -----------------------------------------------------------

def test_every_write_and_delete_keeps_the_index_in_step(ctx):
    """A revision moves the note's one line to the end with its new subject; a delete takes it."""
    obs = _write(ctx, "portal-quirks", "# quirks\n- portal X blocks headless", "scraping gotchas")
    assert obs["created"] and obs["lines"] == 2
    assert _on_disk(ctx, "portal-quirks.md") == "# quirks\n- portal X blocks headless\n"
    assert _on_disk(ctx, "INDEX.md") == "- portal-quirks.md: scraping gotchas\n"
    assert "INDEX.md updated" in format_observation(obs)

    _write(ctx, "scoring", "# scoring", "what 8/10 means")
    assert not _write(ctx, "portal-quirks", "# quirks v2", "gotchas, incl. rate limits")["created"]
    assert _on_disk(ctx, "INDEX.md").splitlines() == [
        "- scoring.md: what 8/10 means", "- portal-quirks.md: gotchas, incl. rate limits"]

    obs = _delete(ctx, "scoring")
    assert obs["deleted"] and obs["existed"]
    assert not (ctx.routine.dir / ".memory" / "scoring.md").exists()
    assert _on_disk(ctx, "INDEX.md") == "- portal-quirks.md: gotchas, incl. rate limits\n"


def test_a_multiline_about_stays_one_index_line(ctx):
    """A line is found by its `- <name>.md:` prefix, so a continuation would be an orphan that no
    revision or delete could reach."""
    _write(ctx, "portal", "x", "scraping gotchas:\n  rate limits\tand captchas")
    assert _on_disk(ctx, "INDEX.md") == "- portal.md: scraping gotchas: rate limits and captchas\n"
    _write(ctx, "portal", "x", "revised")
    _write(ctx, "other", "y", "second")
    _delete(ctx, "portal")
    assert _on_disk(ctx, "INDEX.md") == "- other.md: second\n"


@pytest.mark.parametrize("name", ["index", "INDEX", "INDEX.md"])
def test_the_index_is_read_like_a_note_and_never_written(ctx, name):
    """Under every spelling the digest prints: a run is told to read it, and the engine owns it
    (F910)."""
    _write(ctx, "portal-quirks", "# quirks", "scraping gotchas")
    obs = _read(ctx, name)
    assert obs["index"] and "- portal-quirks.md: scraping gotchas" in obs["content"]
    assert validate_action({"say": "s", "kind": "memory_read", "name": name}) == []
    problems = validate_action({"say": "s", "kind": "memory_write", "name": name,
                                "content": "x", "about": "y"})
    assert any("reserved" in p for p in problems)


def test_a_missing_note_names_the_ones_there_are_and_deleting_it_is_no_error(ctx):
    """The next read can be right without a listing."""
    _write(ctx, "one", "x", "first")
    obs = _read(ctx, "nope")
    assert obs["missing"] and obs["topics"] == ["one"]
    assert "Existing topics: one" in format_observation(obs)
    obs = _delete(ctx, "nope")
    assert obs["deleted"] and not obs["existed"]


# --- an edit in place ----------------------------------------------------------------------

def test_an_anchor_edit_patches_the_note_and_keeps_its_index_line(ctx):
    """The subject of the note has not changed, so `about` is not asked for; a given one still
    revises the line (R2432)."""
    _write(ctx, "case", "# case\n- claim filed\n- awaiting reply\n", "the open claim")
    obs = _edit(ctx, "case", "- awaiting reply", "- refund promised")
    assert "error" not in obs and obs["edited"]
    assert (obs["replacements"], obs["lines"]) == (1, 3)
    assert _on_disk(ctx, "case.md") == "# case\n- claim filed\n- refund promised\n"
    assert _on_disk(ctx, "INDEX.md") == "- case.md: the open claim\n"
    assert "replaced 1 occurrence" in format_observation(obs)
    _edit(ctx, "case", "- refund promised", "- refund paid", about="the claim, settled")
    assert _on_disk(ctx, "INDEX.md") == "- case.md: the claim, settled\n"


def test_a_stale_or_ambiguous_anchor_is_refused_saying_what_to_do(ctx):
    """A missing one says where to copy it from; `all` is the way to mean every occurrence."""
    _write(ctx, "case", "# case\n- one\n- one\n", "the open claim")
    missing = _edit(ctx, "case", "- not in the note", "x")
    assert "anchor not found" in missing["error"] and "memory_read" in missing["error"]
    assert "occurs 2×" in _edit(ctx, "case", "- one", "- two")["error"]
    both = _edit(ctx, "case", "- one", "- two", all=True)
    assert "error" not in both and both["replacements"] == 2
    assert _on_disk(ctx, "case.md") == "# case\n- two\n- two\n"


def test_editing_a_note_that_does_not_exist_teaches_the_whole_write(ctx):
    """The refusal names the field that creates one, and which notes exist."""
    obs = _edit(ctx, "nothing-here", "a", "b")
    assert "no note" in obs["error"] and "'content'" in obs["error"]
    assert obs["topics"] == []


@pytest.mark.parametrize(("fields", "problem"), [
    ({"anchor": "a", "replacement": "b"}, None),
    ({"anchor": "a", "replacement": "b", "about": "revised subject"}, None),
    ({"anchor": "a"}, None),
    ({"content": "x", "about": "a", "anchor": "q"}, "anchor"),
    ({"about": "a"}, "content"),
], ids=["an edit", "an edit with a subject", "a deletion of text", "both forms at once",
        "a whole note with no content"])
def test_the_grammar_takes_an_edit_or_a_whole_note(fields, problem):
    """Both at once is refused, rather than one being preferred silently."""
    problems = validate_action({"say": "s", "kind": "memory_write", "name": "t", **fields})
    assert any(problem in p for p in problems) if problem else problems == []


# --- the advised size ----------------------------------------------------------------------

def test_a_note_over_the_advised_size_is_written_and_told_by_how_much(ctx):
    """Whole or by an edit; and one inside the size hears nothing about it."""
    body = "\n".join(f"- fact {i}" for i in range(MEMORY_NOTE_ADVISED_LINES))
    small = _write(ctx, "big", body, "a mature note")
    assert "over_advised" not in small and "advised" not in format_observation(small)

    obs = _edit(ctx, "big", "- fact 0\n", "- fact 0\n- fact 0b\n- fact 0c\n")
    assert "error" not in obs
    assert (obs["lines"], obs["over_advised"]) == (MEMORY_NOTE_ADVISED_LINES + 2, 2)
    assert "- fact 0c" in _on_disk(ctx, "big.md")
    seen = format_observation(obs)
    assert "2 line(s) over the advised ~100" in seen and "split part of it" in seen

    whole = {"say": "s", "kind": "memory_write", "name": "whole", "about": "a",
             "content": body + "\n- more" * 5}
    assert validate_action(whole) == []
    obs = executor.dispatch(whole, ctx)
    assert obs["over_advised"] == 5 and "5 line(s) over" in format_observation(obs)


# --- reading in windows --------------------------------------------------------------------

def test_a_short_note_arrives_whole(ctx):
    """Paging costs the ordinary read nothing."""
    _write(ctx, "small", "# quirks v2\nsecond line", "a short one")
    obs = _read(ctx, "small")
    assert obs["content"] == "# quirks v2\nsecond line"
    assert obs["lines"] == obs["total_lines"] == 2 and not obs.get("truncated")
    assert "# quirks v2" in format_observation(obs)


def test_a_long_note_is_paged_verbatim(ctx):
    """From any line, or back from the end; the observation says of how many, so a first page is
    not taken for the note (R3980)."""
    body = "\n".join(f"line {n:04d} " + "x" * 60 for n in range(1, 801))
    _write(ctx, "huge", body, "a long one")
    first = _read(ctx, "huge")
    assert (first["start_line"], first["total_lines"]) == (1, 800)
    assert first["end_line"] <= MAX_LINES and "line 0001 " in first["content"]
    assert "of 800" in format_observation(first)

    page = _read(ctx, "huge", start_line=400, max_lines=5)
    assert (page["start_line"], page["end_line"]) == (400, 404)
    assert page["content"].splitlines() == body.splitlines()[399:404]
    tail = _read(ctx, "huge", start_line=-3)
    assert tail["start_line"] == 798
    assert tail["content"].splitlines() == body.splitlines()[-3:]


def test_following_the_pages_reads_every_line_of_a_note(ctx):
    """Each page's end is where the next begins, also where the observation's cap cut it short."""
    body = "\n".join(f"{n:05d} " + "y" * 200 for n in range(1, 400))
    assert len(body) > OBS_CAP_CHARS
    _write(ctx, "walk", body, "a long one")
    seen: list[str] = []
    start = 1
    for _ in range(40):
        obs = _read(ctx, "walk", start_line=start, max_lines=MAX_LINES)
        text = obs["content"]
        if obs.get("truncated"):
            text = text[:text.rindex("\n[... ")]
        seen.extend(text.splitlines())
        if obs["end_line"] >= obs["total_lines"]:
            break
        start = obs["end_line"] + 1
    assert seen == body.splitlines()


def test_a_recorded_read_without_a_window_renders_as_it_was_read():
    """An archived run's observation carries only `lines`, and a replay shows its note rather than
    the renderer's one-line floor."""
    text = format_observation({"kind": "memory_read", "name": "old", "lines": 2,
                               "content": "a\nb"})
    assert text.startswith("OBSERVATION (memory_read old.md, 2 lines):\na\nb")
