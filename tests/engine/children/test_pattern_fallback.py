"""A child whose library pattern cannot be read runs on the builtin body. The child still runs, so
nothing fails and one line of its start observation is all its parent sees; one broken pattern
degrades every child that names it, so the drop is also filed on the fleet's health stream."""

from __future__ import annotations

from pathlib import Path

import pytest

from helpers import health_events, tmp_server
from rsched.authoring import recipe
from rsched.engine.children import build
from rsched.health.vocab import EVENTS
from scripted_endpoint import finish, wait_
from scripted_run import PARENT, run_scripted

EVENT = "child_recipe_unavailable"


@pytest.mark.parametrize("mode", ["parallel", "sequential"])
def test_a_child_that_fell_back_to_the_builtin_pattern_files_a_health_event(
        make_routine, scripted, mode):
    """In either mode the start observation says the pattern was replaced, and the health row
    names who asked for which pattern and why it failed."""
    d, _ep, status, _run_dir, events = run_scripted(make_routine, scripted, [
        (PARENT, {"say": "Delegating.", "kind": "child", "mode": mode, "label": "step",
                  "prompt": "CHILD-N: one step.", "workflow": "no-such-pattern"}),
        ("CHILD-N", finish(summary="did the step")),
        (PARENT, wait_(n=1)),
        (PARENT, finish(summary="done")),
    ], slug="degradeevent")
    assert status == "ok"
    started = next(e["payload"] for e in events if e["type"] == "observation"
                   and e["payload"].get("kind") == "child")
    assert "no-such-pattern" in started["note"] and "builtin fallback" in started["note"]
    rows = health_events(Path(d).parent, event=EVENT)
    assert len(rows) == 1, rows
    assert rows[0]["routine"] == "degradeevent" and rows[0]["recipe"] == "no-such-pattern"
    assert "no-such-pattern" in rows[0]["detail"]
    assert rows[0]["run_id"], "the row must name the parent run that asked"


def test_a_pattern_that_materializes_files_nothing(tmp_path, monkeypatch):
    """The event is an incident, so the ordinary case files none: a stream that logs every start
    is one nobody reads. Asked of the materializer, the seam both callers share, because a
    scripted run stands up no library and every pattern degrades there."""
    server = tmp_server(tmp_path)
    (Path(server.routines_home) / ".control").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(recipe, "materialize", lambda home, slug: "# the pattern\n")
    sub = tmp_path / "sub" / "1"
    sub.mkdir(parents=True)

    slug, note = build.materialize_to_disk(server, "general-task", sub, "do the thing",
                                           parent_slug="nodegrade", parent_run_id="r1")
    assert (slug, note) == ("general-task", "")
    assert "# the pattern" in (sub / "main.md").read_text(encoding="utf-8")
    assert health_events(server.routines_home, event=EVENT) == []


def test_the_event_is_in_the_documented_vocabulary():
    """Every reader filters on `health.vocab.EVENTS`, so an event missing there is written
    and read by nobody."""
    assert EVENT in EVENTS
    assert EVENTS[EVENT].doc.strip(), "the vocabulary entry says what the row means"
