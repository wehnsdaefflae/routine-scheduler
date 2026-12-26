"""A note may carry two dates as DATA: `stale_after`, the last day it is trusted, and `verified`, who
checked it and when. They are rendered on its index line, merged on a revision, and judged when the
digest is composed (D268)."""

from __future__ import annotations

import datetime as dt

from helpers import run_context, server_config
from rsched.engine.actions import executor
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.validate import normalize_action, validate_action
from rsched.engine.memory import index, memfields
from rsched.engine.observations.render import format_observation
from rsched.engine.prompt.digest import state_digest


def _ctx(make_routine, tmp_path, slug="notemeta"):
    return run_context(make_routine(slug=slug), "20261108-070000",
                       server=server_config(libraries_home=tmp_path / "libraries"))


def _write(ctx, name, content, about=None, **extra):
    action = {"kind": "memory_write", "name": name, "content": content, **extra}
    if about is not None:
        action["about"] = about
    return executor.dispatch(action, ctx)


def _index(ctx):
    return (ctx.routine.dir / ".memory" / "INDEX.md").read_text(encoding="utf-8")


def test_the_fields_are_declared_on_the_kind_and_survive_the_contract():
    """An undeclared field is dropped by the normaliser without a word, so the handler would never
    see it."""
    action = {"say": "s", "kind": "memory_write", "name": "n", "content": "c", "about": "a",
              "stale_after": "2026-12-01", "verified": {"by": "human:operator",
                                                        "at": "2026-10-02"}}
    kept = normalize_action(dict(action))
    assert kept["stale_after"] == "2026-12-01"
    assert kept["verified"] == {"by": "human:operator", "at": "2026-10-02"}
    assert validate_action(kept) == []
    for field in index.FIELDS:
        assert field in ACTION_SCHEMA["properties"], field


def test_the_index_line_carries_both_markers(make_routine, tmp_path):
    """The observation repeats them: what could not be rendered was left out, and the run has to see
    what was recorded."""
    ctx = _ctx(make_routine, tmp_path)
    obs = _write(ctx, "portal", "# quirks", "scraping gotchas", stale_after="2026-12-01",
                 verified={"by": "human:operator", "at": "2026-10-02"})
    assert _index(ctx) == ("- portal.md: scraping gotchas · stale after 2026-12-01"
                           " · operator-verified 2026-10-02\n")
    assert obs["meta"]["stale_after"] == "2026-12-01"
    rendered = format_observation(obs)
    assert "stale after 2026-12-01" in rendered
    assert "operator-verified 2026-10-02" in rendered


def test_a_note_without_the_fields_is_untouched(make_routine, tmp_path):
    """No markers, and no `meta` key."""
    ctx = _ctx(make_routine, tmp_path)
    obs = _write(ctx, "plain", "# plain", "what it holds")
    assert _index(ctx) == "- plain.md: what it holds\n"
    assert "meta" not in obs
    assert index.index_suffix({}) == "" and index.index_suffix(None) == ""


def test_a_revision_keeps_a_date_it_does_not_restate(make_routine, tmp_path):
    """Otherwise every ordinary revision would drop the expiry an earlier run recorded."""
    ctx = _ctx(make_routine, tmp_path)
    _write(ctx, "roster", "v1", "who is on call", stale_after="2026-12-01")
    _write(ctx, "roster", "v2", "who is on call, revised")
    assert _index(ctx) == ("- roster.md: who is on call, revised · stale after 2026-12-01\n")
    _write(ctx, "roster", "v3", verified={"by": "run", "at": "2026-11-08"})
    assert _index(ctx) == ("- roster.md: who is on call, revised · stale after 2026-12-01"
                           " · run-verified 2026-11-08\n")


def test_an_unrenderable_value_is_left_out_and_the_note_still_lands(make_routine, tmp_path):
    """Refusing the turn over a malformed date would cost the note, which is the real payload."""
    ctx = _ctx(make_routine, tmp_path)
    obs = _write(ctx, "odd", "# body", "a subject", stale_after="soon",
                 verified={"by": "root", "at": "2026-10-02"})
    assert obs["created"] and "meta" not in obs
    assert _index(ctx) == "- odd.md: a subject\n"
    assert memfields.note_meta({"verified": {"by": "human:operator", "at": "nope"}}) == {}


def test_a_stale_note_gets_its_own_digest_heading(make_routine, tmp_path):
    """Never among the notes the digest says to consult."""
    ctx = _ctx(make_routine, tmp_path)
    _write(ctx, "fresh", "a", "still true", stale_after="2099-01-01")
    _write(ctx, "expired", "b", "priced in July", stale_after="2026-07-30")
    digest = state_digest(ctx.routine.dir, [], [])
    assert ".memory/ notes PAST THEIR stale_after" in digest
    assert "- expired.md: priced in July · stale since 2026-07-30" in digest
    assert "- fresh.md: still true · stale after 2099-01-01" in digest
    index_block = digest.split(index.STALE_HEADING)[0]
    assert "expired.md" not in index_block


def test_partition_is_inclusive_of_the_date_itself():
    """`stale_after` is the last day the note is trusted: it goes stale the day AFTER."""
    lines = ["- n.md: x · stale after 2026-07-30"]
    assert index.partition_stale(lines, on=dt.date(2026, 7, 30)) == (lines, [])
    assert index.partition_stale(lines, on=dt.date(2026, 7, 31)) == ([], lines)
    assert index.partition_stale(["- p.md: no date"], on=dt.date(2026, 7, 31)) == (
        ["- p.md: no date"], [])


def test_markers_round_trip_off_the_index_line():
    """The line is the only place they are kept."""
    line = ("- n.md: what it holds · stale after 2026-12-01"
            " · operator-verified 2026-10-02")
    assert index.about_of(line) == "what it holds"
    assert index.meta_of(line) == {"stale_after": "2026-12-01",
                                      "verified": {"by": "human:operator", "at": "2026-10-02"}}
    assert index.index_suffix(index.meta_of(line)) == line.split("holds", 1)[1]
