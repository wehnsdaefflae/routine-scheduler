"""Retiring a reminder: the row and its whole tally stay as evidence, it stops firing at once, and
the annotation says who withdrew it, when and why."""

from __future__ import annotations

import pytest

from helpers import reminder, seed_local_reminders
from reminder_builders import routine_holding
from rsched.reminders import dead, liveset, store

CURATOR = "rules-review"
RID = "rem-20260921-024619-1"
TALLY = {"fires": 22, "could_not": 8, "would_have": 6, "didnt": 4}


@pytest.fixture
def holder(tmp_path):
    """A routine holding one row with a history."""
    return routine_holding(tmp_path, "holder", [reminder(RID, "^util:remote ", **TALLY)])


def _live(holder, run="holder:1"):
    return [r.id for r in liveset.active(holder, holder.parent / "lib", "local", run_id=run)]


def test_a_retired_row_keeps_its_whole_tally_and_stops_firing(holder):
    """The tally is the evidence, so the row stays readable while the live set drops it."""
    assert _live(holder) == [RID]
    dead.annotate(holder, RID, by=CURATOR, reason="premise disproved at the source",
                  at="2026-11-02")
    [row] = store.load_local(holder)[0]
    assert row.id == RID and row.stats == {**store.blank_stats(), **TALLY}
    assert store.looks_too_broad(row.stats) is True
    assert _live(holder) == []


def test_the_annotation_records_who_when_and_why_and_the_console_shows_it(holder):
    """A dead row is still listed, so it must not read as a live one."""
    dead.annotate(holder, RID, by=CURATOR, reason="redundant", at="2026-11-02")
    mark = {"by": CURATOR, "at": "2026-11-02", "reason": "redundant"}
    assert store.read_dead(holder) == {RID: mark}
    [shown] = dead.decorate(holder, store.load_local(holder)[0])
    assert (shown["id"], shown["dead"]) == (RID, mark)


@pytest.mark.parametrize(("rid", "reason"), [(RID, "  "), ("rem-nope", "r")],
                         ids=["no reason", "a row it does not hold"])
def test_an_annotation_that_says_nothing_or_names_nothing_is_not_written(holder, rid, reason):
    """A row retired with no stated reason is worse than one left live."""
    assert dead.annotate(holder, rid, by=CURATOR, reason=reason, at="2026-11-02") is None
    assert store.read_dead(holder) == {}


def test_the_holders_own_later_write_carries_the_annotation(holder):
    """`save_local` rewrites the whole file: a key it dropped would bring the dead row back."""
    dead.annotate(holder, RID, by=CURATOR, reason="disproved", at="2026-11-02")
    kept, gstats = store.load_local(holder)
    seed_local_reminders(holder, [*kept, reminder("rem-new", "^util:other")], gstats)
    assert set(store.read_dead(holder)) == {RID}
    assert _live(holder) == ["rem-new"]


def test_deleting_a_dead_row_takes_its_annotation_with_it(holder):
    """An annotation keyed to an id no row has would misstate the store's history."""
    seed_local_reminders(holder, [reminder("rem-a", "^util:x"), reminder("rem-b", "^util:y")])
    for rid in ("rem-a", "rem-b"):
        dead.annotate(holder, rid, by=CURATOR, reason="disproved", at="2026-11-02")
    kept, gstats = store.load_local(holder)
    store.save_local(holder, [r for r in kept if r.id != "rem-a"], gstats)
    dead.forget(holder, "rem-a")
    assert set(store.read_dead(holder)) == {"rem-b"}
