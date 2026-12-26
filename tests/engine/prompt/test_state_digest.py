"""The STATE DIGEST — what earlier runs left this one. A block with something to say is there, one
with nothing is absent, a growing one is capped and names where the rest is, and composing it
consumes nothing."""

from __future__ import annotations

import os

from rsched.engine.prompt.digest import DIR_LIST_MAX, PLAN_MAX_LINES, state_digest
from rsched.messages import inbox


def test_the_digest_carries_where_the_routine_stands(make_routine):
    """The phase, the stage files, the last run's result, and what was asked and answered since."""
    d = make_routine(slug="dig")
    first = state_digest(d, [], [])
    assert "(none recorded — likely the first run)" in first and "(no previous runs)" in first
    (d / "state" / "phase.json").write_text('{"phase": "steady", "note": "n"}')
    (d / "stages").mkdir(exist_ok=True)
    (d / "stages" / "discover.md").write_text("# discover")
    for ts, text in (("20260630-070000", "The one before."), ("20260701-070000", "The outcome.")):
        (d / "runs" / ts).mkdir(parents=True)
        (d / "runs" / ts / "result.md").write_text(text)
    digest = state_digest(d, deferred_qa=[{"qid": "q1", "question": "Q?", "answer": "A!"}],
                          open_qs=[{"qid": "q2", "question": "Open?", "asked": "20260707"}])
    for part in ('"phase": "steady"', "phase.json",
                 "(read the relevant one on demand with read_file): discover.md",
                 "Last run result (20260701-070000):\nThe outcome.", "- Q: Q?\n  A: A!",
                 "- [q2] Open? (asked 20260707)"):
        assert part in digest, part
    assert "The one before." not in digest


def test_freight_this_leg_may_not_consume_is_named_and_left(make_routine):
    """A resumed leg drains only the live vias, so what waits for the next fresh run is named, or
    the run describes an answered decision as open. Its first line only, and nothing is
    consumed (F529)."""
    d = make_routine(slug="freight")
    assert "QUEUED FOR THIS ROUTINE" not in state_digest(d, [], [])
    inbox.file_message(d, "[AUDIT decision · D141] selected: option B\nsecond line",
                       via="web-audit", extra={"kind": "decision"})
    inbox.file_message(d, "R1815: the util needs a flag", via="report", name="rep-R1815",
                       extra={"report": "R1815", "from": "sibling"})
    inbox.file_message(d, "talking to THIS run", via="web")
    digest = state_digest(d, [], [])
    assert "QUEUED FOR THIS ROUTINE'S NEXT FRESH RUN" in digest
    assert "[AUDIT decision · D141] selected: option B" in digest and "second line" not in digest
    assert "[report R1815 from sibling]" in digest
    assert "talking to THIS run" not in digest
    assert len(list((d / "inbox").glob("msg-*.json"))) == 3


def test_the_working_plan_rides_whole_until_it_is_overgrown(make_routine):
    """`state/plan.md` is the run's own decomposition, so a later reply opens on where the job
    stands. It is a skeleton: a longer one is cut, and the run is told where the rest belongs."""
    d = make_routine(slug="plandig")
    assert "WORKING PLAN" not in state_digest(d, [], [])
    plan = d / "state" / "plan.md"
    plan.write_text("# goal: port the reader\n- [x] inventory\n- [>] port readmodels/\n",
                    encoding="utf-8")
    digest = state_digest(d, [], [])
    assert "WORKING PLAN" in digest and "Delete the file once the job is finished" in digest
    assert "# goal: port the reader\n- [x] inventory\n- [>] port readmodels/" in digest
    plan.write_text("\n".join(f"- step {i}." for i in range(PLAN_MAX_LINES + 20)),
                    encoding="utf-8")
    overgrown = state_digest(d, [], [])
    assert f"- step {PLAN_MAX_LINES - 1}." in overgrown
    assert f"- step {PLAN_MAX_LINES}." not in overgrown
    assert "20 more lines — read_file state/plan.md" in overgrown


def test_the_artifacts_line_names_the_surface_and_says_only_what_it_knows(make_routine):
    """A run that never wrote a file is the one that must be told where a deliverable goes, so the
    line is unconditional. It lists top-level files, so a store whose files are all one level down
    is not called empty (D351)."""
    d = make_routine(slug="artdig")
    absent = state_digest(d, [], [])
    assert "artifacts/ is empty" in absent and "write a deliverable to artifacts/<name>" in absent
    nested = d / "artifacts" / "2026-12" / "reports"
    nested.mkdir(parents=True)
    assert "artifacts/ is empty" in state_digest(d, [], [])
    (nested / "a.md").write_text("one", encoding="utf-8")
    (nested / "b.md").write_text("two", encoding="utf-8")
    deep = state_digest(d, [], [])
    assert "artifacts/ is empty" not in deep
    assert "holds no file directly, though 2 are in subdirectories of it" in deep
    (d / "artifacts" / "report.md").write_text("# findings", encoding="utf-8")
    digest = state_digest(d, [], [])
    assert "artifacts/ delivered so far" in digest and "report.md (10B)" in digest
    assert "UPDATES that artifact in place" in digest and "artifacts/ is empty" not in digest


def test_a_directory_listing_is_capped_and_keeps_the_newest(make_routine):
    """The digest is re-read on every turn, so an uncapped listing taxes the whole run."""
    d = make_routine(slug="bigstate")
    for i in range(DIR_LIST_MAX + 25):
        path = d / "state" / f"row-{i:03d}.json"
        path.write_text("{}", encoding="utf-8")
        os.utime(path, (1_700_000_000 + i, 1_700_000_000 + i))
    digest = state_digest(d, [], [])
    assert "and 25 more file(s) not listed" in digest
    assert f"row-{DIR_LIST_MAX + 24:03d}.json" in digest and "row-025.json" in digest
    assert "row-024.json" not in digest


def test_background_tasks_are_listed_with_whether_their_result_arrived(make_routine):
    """The run answers "how is it going?" from this list."""
    d = make_routine(slug="bgdig")
    assert "Background tasks you launched" not in state_digest(d, [], [])
    (d / "state" / "background.json").write_text(
        '[{"taskid": "bg-x-1", "label": "scrape", "state": "finished", "delivered": true},'
        ' {"taskid": "bg-x-2", "label": "convert", "state": "running", "delivered": false}]',
        encoding="utf-8")
    digest = state_digest(d, [], [])
    assert "Background tasks you launched" in digest
    assert "- [finished] scrape (id bg-x-1) — result already delivered" in digest
    assert "- [running] convert (id bg-x-2) — still running" in digest


def test_the_held_rules_are_named_with_their_moments(make_routine):
    """The run learns what to read before which moment, and the prose stays one read away."""
    d = make_routine(slug="lens")
    digest = state_digest(d, [], [], held_rules=["ask-policy — before any question",
                                                 "decision-record — at a decision"])
    assert "- ask-policy — before any question\n- decision-record — at a decision" in digest
    assert "read_rule" in digest
    assert "GENERAL RULES you practise" not in state_digest(d, [], [])


def test_the_memory_index_is_shown_or_its_absence_is(make_routine):
    """The index when there is one, the bare note names when it is missing, nothing when there is
    no notebook, and a long index points at the action that reads the whole."""
    d = make_routine(slug="mem")
    assert ".memory" not in state_digest(d, [], [])
    mem = d / ".memory"
    mem.mkdir()
    (mem / "quirks.md").write_text("# quirks\n", encoding="utf-8")
    missing = state_digest(d, [], [])
    assert "INDEX.md is MISSING" in missing and "quirks.md" in missing
    (mem / "INDEX.md").write_text("- quirks.md: env surprises\n", encoding="utf-8")
    shown = state_digest(d, [], [])
    assert "- quirks.md: env surprises" in shown and "MISSING" not in shown
    assert ".memory/ index" in shown
    assert "memory_read the relevant topic before re-discovering anything" in shown
    (mem / "INDEX.md").write_text("\n".join(f"- f{i}.md: x" for i in range(70)), encoding="utf-8")
    long = state_digest(d, [], [])
    assert "`memory_read name=index`" in long and "full 70 lines" in long
    assert "- f59.md: x" in long and "- f60.md: x" not in long
