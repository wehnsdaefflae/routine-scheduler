"""The observation renderer's two floors (engine/observations/floor.py) and the suite's render guard."""

import pytest

import render_guard
from helpers import health_events, run_context, server_config, server_for
from rsched.engine.actions import executor
from rsched.engine.actions.actionschema import KINDS
from rsched.engine.loop.history import replay_messages
from rsched.engine.loop.runtime import run_routine
from rsched.engine.memory.notebook import MEMORY_NOTE_ADVISED_LINES
from rsched.engine.observations import floor, render
from rsched.engine.observations.render import format_observation
from rsched.runs.transcript import read_events

TS = "20261011-120001"
SENTINEL = "E-7f3a: the action could not do what it was asked"
#: The identity keys real error observations carry (fsops, read, write, notebook, executor, subruns).
IDENTITY = {"path": "state/x.md", "name": "x", "handle": "bg-1", "slug": "x", "n": 1}

# ---- the renderer table --------------------------------------------------------------------


def test_the_renderer_table_names_real_kinds_and_no_kind_twice():
    """The family tables are merged by key, so a kind two of them claim would silently lose one
    wording, and a misspelled one would read as raw JSON."""
    from rsched.engine.actions.retiredkinds import RETIRED
    from rsched.engine.observations import (
        asks,
        children,
        commands,
        files,
        library,
        memory,
        reports,
        retired,
        routines,
    )

    families = (asks, children, commands, files, library, memory, reports, retired, routines)
    claimed = [kind for family in families for kind in family.RENDERERS]
    assert len(claimed) == len(set(claimed))
    assert set(render.RENDERERS) == {"do_nothing", *claimed} <= set(KINDS) | set(RETIRED)


# ---- floor 1: an error result, for every action kind --------------------------------------


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("extra", [{}, IDENTITY], ids=["bare", "identified"])
def test_every_action_kind_words_an_error_result_and_shows_it(kind, extra):
    """No kind may raise on an error result or render it as something else: before the floor,
    19 of the 33 kinds did one or the other (memory_write among them)."""
    text = format_observation({"kind": kind, "error": SENTINEL, **extra})
    assert SENTINEL in text
    assert text.startswith("OBSERVATION (")


@pytest.mark.parametrize("kind", sorted(set(KINDS) - floor.OWN_ERRORS))
def test_a_kind_without_error_wording_of_its_own_gets_the_generic_failure(kind):
    assert format_observation({"kind": kind, "path": "state/x.md", "error": SENTINEL}) == (
        f"OBSERVATION ({kind} state/x.md FAILED): {SENTINEL}")


@pytest.mark.parametrize("kind", sorted(floor.OWN_ERRORS))
def test_a_kind_listed_as_wording_its_own_errors_really_does(kind, monkeypatch):
    """The other direction: membership is a claim about the kind's renderer, so it is checked
    with the generic line switched OFF — a kind listed here whose renderer ignores `error` would
    otherwise be shown a success (or raise) and pass because the floor covered for it."""
    monkeypatch.setattr(floor, "failed", lambda obs, kind: None)
    for extra in ({}, IDENTITY):
        assert SENTINEL in format_observation({"kind": kind, "error": SENTINEL, **extra})


def test_the_own_errors_list_names_only_real_kinds():
    """A live kind, or one that RETIRED into a util capability (D288) — never a typo. A retired kind's
    RECORDED results are still rendered and floor 1 runs before the per-kind chain, so dropping its
    name here would make an old error read differently than it did live; the guard keeps its force,
    since the set may hold no name that is not one or the other."""
    from rsched.engine.actions.retiredkinds import RETIRED

    assert set(KINDS) | set(RETIRED) >= floor.OWN_ERRORS
    assert floor.OWN_ERRORS & set(RETIRED) == {"llm", "decide"}


def test_the_generic_failure_names_what_the_action_was_about():
    assert format_observation({"kind": "move", "src": "a.md", "dst": "b/a.md",
                               "error": "no such file"}) == (
        "OBSERVATION (move a.md → b/a.md FAILED): no such file")
    long = "x" * 900   # the generic JSON line cut a long error at 500 characters
    assert long in format_observation({"kind": "delete", "path": "p", "error": long})


# ---- the incident: memory_write's refusals --------------------------------------------------


def _ctx(make_routine, tmp_path):
    return run_context(make_routine(slug="memfloor"), TS,
                       server=server_config(libraries_home=tmp_path / "libraries"))


def test_each_memory_write_refusal_reads_as_one(make_routine, tmp_path):
    ctx = _ctx(make_routine, tmp_path)
    body = "\n".join(f"- fact {i}" for i in range(MEMORY_NOTE_ADVISED_LINES))
    executor.dispatch({"kind": "memory_write", "name": "big", "content": body,
                       "about": "a mature note"}, ctx)
    edit = {"kind": "memory_write", "name": "big", "anchor": "- fact 0"}

    # the size refusal the specimen met no longer exists (notebook: the size is advice), so the
    # write lands and its words are a SUCCESS that names the overrun
    over = format_observation(executor.dispatch({**edit, "replacement": "a\nb\nc"}, ctx))
    assert "edit mode" in over and "2 line(s) over the advised" in over
    stale = format_observation(executor.dispatch({**edit, "anchor": "- gone"}, ctx))
    assert "NOT written" in stale and "anchor not found" in stale
    missing = format_observation(executor.dispatch({**edit, "name": "nothing"}, ctx))
    assert "NOT written" in missing and missing.endswith("Existing topics: big.")


def test_the_incident_run_reads_its_refusal_and_resumes(make_routine, scripted):
    """scheduler-builder:20261011-120001, end to end: the refused edit is read, the run finishes
    on its own summary, and a resume replays the stored refusal without raising."""
    d = make_routine(slug="memincident")
    body = "\n".join(f"- fact {i}" for i in range(MEMORY_NOTE_ADVISED_LINES - 4))
    over = {"say": "Recording the look.", "kind": "memory_write", "name": "ui",
            "anchor": "- no such fact", "replacement": "\n".join(f"- new {i}" for i in range(12))}
    ep = scripted([{"say": "Seeding.", "kind": "memory_write", "name": "ui", "content": body,
                    "about": "how to look at the UI"},
                   over,
                   {"say": "Done.", "kind": "finish", "status": "ok", "summary": "four shipped"}])
    assert run_routine(d, server_for(d), run_ts=TS)[0] == "ok"
    seen = ep.calls[2]["messages"][-1]["content"]
    assert "memory_write ui.md NOT written" in seen and "anchor not found" in seen

    scripted([{"say": "Again.", "kind": "finish", "status": "ok", "summary": "resumed"}])
    assert run_routine(d, server_for(d), run_ts=TS, resume_from=TS)[0] == "ok"


# ---- floor 2: a renderer that raises --------------------------------------------------------


@pytest.fixture
def broken_memory_read(monkeypatch):
    """The production floor back in place, and memory_read's renderer broken the way 0.410.0
    broke memory_write's — a success field read off a result that does not carry it."""
    monkeypatch.setattr(floor, "defect_text", render_guard.REAL_DEFECT_TEXT)
    monkeypatch.setitem(render.RENDERERS, "memory_read", lambda obs: f"{obs['lines']}")


OBS = {"kind": "memory_read", "name": "ui", "content": "the note", "media": [{"data": "QUJD"}]}


@pytest.mark.usefixtures("broken_memory_read")
def test_a_raising_renderer_shows_the_raw_result_and_names_the_defect():
    text, defect = render.render_observation(OBS)
    assert defect is not None
    assert defect.startswith("KeyError: 'lines' at ")
    assert "the engine could not word this result: KeyError: 'lines'" in text
    assert '"content": "the note"' in text          # the result itself, so the run can act
    assert "QUJD" not in text                       # never the media bytes
    assert format_observation(OBS) == text          # a replay rebuilds the prompt byte for byte


@pytest.mark.usefixtures("broken_memory_read")
def test_a_live_defect_is_recorded_once_and_a_replay_records_nothing(make_routine, scripted):
    d = make_routine(slug="renderboom")
    ep = scripted([{"say": "Reading.", "kind": "memory_read", "name": "ui"},
                   {"say": "Done.", "kind": "finish", "status": "ok", "summary": "it went on"}])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)

    assert status == "ok"                           # the defect cost a line, not the run
    assert "the engine could not word this result" in ep.calls[1]["messages"][-1]["content"]
    events, _ = read_events(run_dir / "transcript.jsonl")
    errors = [e for e in events if e["type"] == "error" and e["payload"]["where"] == "render"]
    assert len(errors) == 1 and errors[0]["payload"]["kind"] == "memory_read"
    rows = health_events(d.parent, event=floor.EVENT, routine="renderboom")
    assert len(rows) == 1 and "KeyError: 'lines'" in rows[0]["detail"]

    replay_messages(events)                         # a resume: same words, nothing filed
    assert len(health_events(d.parent, event=floor.EVENT)) == 1


@pytest.mark.parametrize("ride", [{"then_script_skipped": "the write did not land"},
                                  {"then_script": {"kind": "script", "name": "p", "exit": 0}}])
def test_a_defect_in_a_write_that_carried_a_script_is_named_too(monkeypatch, ride):
    """The two halves are worded separately, and a defect in either must still reach the record
    rather than stop at the text the run reads."""
    monkeypatch.setattr(floor, "defect_text", render_guard.REAL_DEFECT_TEXT)
    text, defect = render.render_observation({"kind": "write_file", "path": "a.md", **ride})
    assert defect is not None and defect.startswith("KeyError: 'bytes' at ")
    assert "the engine could not word this result" in text


def test_the_event_is_an_incident_not_a_standing_condition():
    from rsched.health.vocab import REPEAT_COOLDOWN_HOURS
    assert floor.EVENT not in REPEAT_COOLDOWN_HOURS


# ---- the guard itself -----------------------------------------------------------------------


def test_in_the_suite_a_renderer_defect_fails_instead_of_falling_back(monkeypatch):
    monkeypatch.setitem(render.RENDERERS, "memory_read", lambda obs: obs["lines"])
    with pytest.raises(AssertionError, match="renderer raised on a 'memory_read' result"):
        format_observation({"kind": "memory_read", "name": "ui"})


def test_every_observation_a_dispatch_seam_returns_is_rendered(make_routine, tmp_path,
                                                               monkeypatch):
    rendered = []
    monkeypatch.setattr(render_guard, "format_observation", rendered.append)
    obs = executor.dispatch({"kind": "memory_read", "name": "nothing"},
                            _ctx(make_routine, tmp_path))
    assert rendered == [obs]
