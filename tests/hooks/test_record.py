"""One hook record for every mechanism: five fields (trigger, addressee, payload, delivery,
disposition) beside its provenance, and values taken from one declared vocabulary."""

from __future__ import annotations

import pytest

from rsched.hooks import mirror as hookmirror
from rsched.hooks import model as hooks
from rsched.hooks import store as hookstore
from rsched.items import records
from rsched.messages.reports import ledger
from rsched.reminders import store as remstore
from rsched.scheduling import scheduleproj


def test_the_five_fields_are_the_whole_record():
    """No mechanism may add a field: that is what makes this one mechanism and not several
    stores sharing a name."""
    row = hooks.Hook(id="h1").as_record()
    assert set(row) == {"id", "ts", "source", "trigger", "addressee", "payload", "delivery",
                        "disposition", "origin"}


@pytest.mark.parametrize(("kind", "name", "rendered"), [
    ("routine", "self-audit", "routine:self-audit"),
    ("run", "r:20260919-090000", "run:r:20260919-090000"),
    ("child", "F677", "child:F677"),
    ("parent", "", "parent"),
    ("triage", "", "triage"),
])
def test_an_addressee_has_one_spelling(kind, name, rendered):
    """The addressee is the only part of a hook another run parses, so a second spelling of
    it would be a special case in the one addressing scheme."""
    assert hooks.addressee(kind, name) == rendered


def test_an_unknown_addressee_kind_is_refused():
    with pytest.raises(ValueError, match="unknown hook addressee kind"):
        hooks.addressee("everyone")


def test_only_a_hold_can_change_what_runs():
    """Every other delivery rides an observation or a prompt section, so a new addressee can
    never alter control flow."""
    assert hooks.Hook(id="h1", delivery="hold_before_action").holds()
    for delivery in ("next_prompt", "turn_boundary", "decisions_page"):
        assert not hooks.Hook(id="h1", delivery=delivery).holds()


def test_a_row_from_a_newer_build_still_reads():
    """The stream is append-only and shared, so a value this build does not know reads as
    what it says instead of failing every reader."""
    hook = hooks.from_record({"id": "h9", "trigger": {"kind": "teleport"},
                              "delivery": "carrier_pigeon", "disposition": "quantum",
                              "unknown_field": 42})
    assert hook.id == "h9"
    assert hook.trigger == {"kind": "teleport"}
    assert not hook.holds()


def test_every_writer_stays_inside_the_declared_vocabulary(tmp_path):
    """One row from each writer: a report, a one-shot armed and fired, a reminder written and one
    retired by a curator, a run-tree message, an injection and an item sighting."""
    home = tmp_path / "routines"
    (home / ".control").mkdir(parents=True)
    ledger.file_report(home, routine="builder", run_id="builder:1", title="t",
                       target="self-audit")
    scheduleproj.record_armed(home, {"id": "once-1", "fire_at": "2030-01-01T00:00:00+00:00",
                                     "requested_by": "alpha"}, "alpha")
    scheduleproj.record_event(home, hook_id="once-1", event="fired")
    for disposition in ("", "dead"):
        hookmirror.record_reminder(home, record={"id": "rem-1", "regex": "^shell: rm "},
                                   routine="curator", run_id="curator:1", target="alpha",
                                   disposition=disposition)
    hookmirror.record_runtree(home, hook_id="rt-1", routine="alpha", run_id="alpha:1", turn=2,
                              addressee="parent", title="t", delivered=False)
    hookmirror.record_injection(home, run_id="alpha:1", turn=3, via="web", text="stop")
    hookstore.append(home, records.observed_hook(ids=["i-1"], report={}, ts=""))

    rows = hookstore.read_hooks(home)

    assert [row.source for row in rows] == [
        "report", "schedule_once", "schedule_once", "reminder", "reminder", "runtree",
        "injection", "item"]
    assert {row.source for row in rows} == set(hooks.SOURCES)
    for row in rows:
        assert row.trigger.get("kind") in hooks.TRIGGERS, row
        assert row.delivery in hooks.DELIVERIES, row
        assert row.disposition in hooks.DISPOSITIONS, row
        if row.trigger.get("kind") == "match":
            assert row.trigger.get("match") in hooks.TRIGGER_KINDS, row


def test_the_reminder_stores_kinds_are_the_declared_trigger_kinds():
    """One vocabulary and not two kept equal: a second definition would let a reminder
    record a trigger the hook store calls unknown."""
    assert remstore.KINDS is hooks.TRIGGER_KINDS
    assert remstore.HOLDING_KINDS is hooks.HOLDING_KINDS
    assert remstore.DEFAULT_KIND == hooks.DEFAULT_TRIGGER_KIND
