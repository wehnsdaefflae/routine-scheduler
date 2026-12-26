"""Wording a result never costs a run its result. Every kind says an error it is handed; and a
renderer that raises costs ONE LINE: the run reads the raw result and what broke, the defect is on
record once, and a replay words it the same. In the suite the same defect is a failure."""

from __future__ import annotations

import pytest

import render_guard
from helpers import health_events, run_context, server_config, server_for
from rsched.core.actionkinds import KINDS
from rsched.engine.actions import executor
from rsched.engine.actions.retiredkinds import RETIRED
from rsched.engine.loop.history import replay_messages
from rsched.engine.loop.runtime import run_routine
from rsched.engine.memory.notebook import MEMORY_NOTE_ADVISED_LINES
from rsched.engine.observations import (
    asks,
    children,
    commands,
    files,
    floor,
    library,
    memory,
    render,
    reports,
    retired,
    routines,
)
from rsched.engine.observations.render import format_observation
from rsched.health.vocab import REPEAT_COOLDOWN_HOURS
from rsched.runs.transcript import read_events
from scripted_endpoint import finish

TS = "20261011-120001"
SENTINEL = "E-7f3a: the action could not do what it was asked"
#: Every identity key a real error observation may carry.
IDENTITY = {"path": "state/x.md", "name": "x", "handle": "bg-1", "slug": "x", "n": 1}

# ---- the renderer table --------------------------------------------------------------------


def test_the_renderer_table_names_real_kinds_and_no_kind_twice():
    """The families are merged by key, so a kind that two of them claim would lose one wording and a
    misspelled one would read as raw JSON."""
    families = (asks, children, commands, files, library, memory, reports, retired, routines)
    claimed = [kind for family in families for kind in family.RENDERERS]
    assert len(claimed) == len(set(claimed))
    assert set(render.RENDERERS) == {"do_nothing", *claimed} <= set(KINDS) | set(RETIRED)


# ---- floor 1: an error result, for every action kind --------------------------------------


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("extra", [{}, IDENTITY], ids=["bare", "identified"])
def test_every_action_kind_words_an_error_result_and_shows_it(kind, extra):
    """None may raise on one, or word it as a success."""
    text = format_observation({"kind": kind, "error": SENTINEL, **extra})
    assert SENTINEL in text
    assert text.startswith("OBSERVATION (")


@pytest.mark.parametrize("kind", sorted(set(KINDS) - floor.OWN_ERRORS))
def test_a_kind_without_error_wording_of_its_own_gets_the_generic_failure(kind):
    """It names the kind and what it was about."""
    assert format_observation({"kind": kind, "path": "state/x.md", "error": SENTINEL}) == (
        f"OBSERVATION ({kind} state/x.md FAILED): {SENTINEL}")


@pytest.mark.parametrize("kind", sorted(floor.OWN_ERRORS))
def test_a_kind_listed_as_wording_its_own_errors_really_does(kind, monkeypatch):
    """With the generic line switched off, or it would cover for a renderer that ignores the error."""
    monkeypatch.setattr(floor, "failed", lambda obs, kind: None)
    for extra in ({}, IDENTITY):
        assert SENTINEL in format_observation({"kind": kind, "error": SENTINEL, **extra})


def test_the_own_errors_list_names_only_real_kinds():
    """Live, or retired into a util capability, whose recorded results must read as they did (D288)."""
    assert set(KINDS) | set(RETIRED) >= floor.OWN_ERRORS
    assert floor.OWN_ERRORS & set(RETIRED) == {"llm", "decide"}


def test_the_generic_failure_names_what_the_action_was_about():
    """And gives the whole error, however long."""
    assert format_observation({"kind": "move", "src": "a.md", "dst": "b/a.md",
                               "error": "no such file"}) == (
        "OBSERVATION (move a.md → b/a.md FAILED): no such file")
    long = "x" * 900
    assert long in format_observation({"kind": "delete", "path": "p", "error": long})


def _ctx(make_routine, tmp_path):
    return run_context(make_routine(slug="memfloor"), TS,
                       server=server_config(libraries_home=tmp_path / "libraries"))


def test_each_memory_write_refusal_reads_as_one(make_routine, tmp_path):
    """A write over the advised size is none: it lands, and its words are a success."""
    ctx = _ctx(make_routine, tmp_path)
    body = "\n".join(f"- fact {i}" for i in range(MEMORY_NOTE_ADVISED_LINES))
    executor.dispatch({"kind": "memory_write", "name": "big", "content": body,
                       "about": "a mature note"}, ctx)
    edit = {"kind": "memory_write", "name": "big", "anchor": "- fact 0"}

    over = format_observation(executor.dispatch({**edit, "replacement": "a\nb\nc"}, ctx))
    assert "edit mode" in over and "2 line(s) over the advised" in over
    stale = format_observation(executor.dispatch({**edit, "anchor": "- gone"}, ctx))
    assert "NOT written" in stale and "anchor not found" in stale
    missing = format_observation(executor.dispatch({**edit, "name": "nothing"}, ctx))
    assert "NOT written" in missing and missing.endswith("Existing topics: big.")


def test_a_refused_memory_write_is_read_by_the_run_and_replayed(make_routine, scripted):
    """End to end: the next turn's prompt holds the refusal, the run finishes on its own summary,
    and a resume replays the stored result."""
    d = make_routine(slug="memrefused")
    ep = scripted([{"say": "Seeding.", "kind": "memory_write", "name": "ui", "content": "- a",
                    "about": "how to look at the UI"},
                   {"say": "Recording.", "kind": "memory_write", "name": "ui",
                    "anchor": "- no such fact", "replacement": "- new"},
                   finish()])
    assert run_routine(d, server_for(d), run_ts=TS)[0] == "ok"
    seen = ep.calls[2]["messages"][-1]["content"]
    assert "memory_write ui.md NOT written" in seen and "anchor not found" in seen
    scripted([finish(summary="resumed")])
    assert run_routine(d, server_for(d), run_ts=TS, resume_from=TS)[0] == "ok"


# ---- floor 2: a renderer that raises --------------------------------------------------------


@pytest.fixture
def broken_memory_read(monkeypatch):
    """The production floor back in place, over a renderer that reads a field the result has not."""
    monkeypatch.setattr(floor, "defect_text", render_guard.REAL_DEFECT_TEXT)
    monkeypatch.setitem(render.RENDERERS, "memory_read", lambda obs: f"{obs['lines']}")


OBS = {"kind": "memory_read", "name": "ui", "content": "the note", "media": [{"data": "QUJD"}]}


@pytest.mark.usefixtures("broken_memory_read")
def test_a_raising_renderer_shows_the_raw_result_and_names_the_defect():
    """The run can still act on it, never on the media bytes, and a replay rebuilds the same words."""
    text, defect = render.render_observation(OBS)
    assert defect is not None
    assert defect.startswith("KeyError: 'lines' at ")
    assert "the engine could not word this result: KeyError: 'lines'" in text
    assert '"content": "the note"' in text
    assert "QUJD" not in text
    assert format_observation(OBS) == text


@pytest.mark.usefixtures("broken_memory_read")
def test_a_live_defect_is_recorded_once_and_a_replay_records_nothing(make_routine, scripted):
    """One transcript error and one health event; the run goes on to its finish."""
    d = make_routine(slug="renderboom")
    ep = scripted([{"say": "Reading.", "kind": "memory_read", "name": "ui"},
                   finish()])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)

    assert status == "ok"
    assert "the engine could not word this result" in ep.calls[1]["messages"][-1]["content"]
    events, _ = read_events(run_dir / "transcript.jsonl")
    errors = [e for e in events if e["type"] == "error" and e["payload"]["where"] == "render"]
    assert len(errors) == 1 and errors[0]["payload"]["kind"] == "memory_read"
    rows = health_events(d.parent, event=floor.EVENT, routine="renderboom")
    assert len(rows) == 1 and "KeyError: 'lines'" in rows[0]["detail"]

    replay_messages(events)
    assert len(health_events(d.parent, event=floor.EVENT)) == 1


@pytest.mark.parametrize("ride", [{"then_script_skipped": "the write did not land"},
                                  {"then_script": {"kind": "script", "name": "p", "exit": 0}}])
def test_a_defect_in_a_write_that_carried_a_script_is_named_too(monkeypatch, ride):
    """The two halves are worded apart, and a defect in either must reach the record."""
    monkeypatch.setattr(floor, "defect_text", render_guard.REAL_DEFECT_TEXT)
    text, defect = render.render_observation({"kind": "write_file", "path": "a.md", **ride})
    assert defect is not None and defect.startswith("KeyError: 'bytes' at ")
    assert "the engine could not word this result" in text


def test_the_event_is_an_incident_not_a_standing_condition():
    """So it has no repeat cooldown."""
    assert floor.EVENT not in REPEAT_COOLDOWN_HOURS


# ---- the guard itself -----------------------------------------------------------------------


def test_in_the_suite_a_renderer_defect_fails_instead_of_falling_back(monkeypatch):
    """Or the floor would hide it from every test."""
    monkeypatch.setitem(render.RENDERERS, "memory_read", lambda obs: obs["lines"])
    with pytest.raises(AssertionError, match="renderer raised on a 'memory_read' result"):
        format_observation({"kind": "memory_read", "name": "ui"})


def test_every_observation_a_dispatch_seam_returns_is_rendered(make_routine, tmp_path,
                                                               monkeypatch):
    """The guard words what each test dispatches, also where the test never looks at the words."""
    rendered = []
    monkeypatch.setattr(render_guard, "format_observation", rendered.append)
    obs = executor.dispatch({"kind": "memory_read", "name": "nothing"},
                            _ctx(make_routine, tmp_path))
    assert rendered == [obs]
