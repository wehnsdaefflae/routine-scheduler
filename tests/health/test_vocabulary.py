"""How each blocked-work event's rows are measured (`health.vocab`): a standing condition by how
long it has stood, an incident by how often it happened; and what its `routine` field names."""

import pytest

from health_rows import write_health
from held_clock import ago, hold_clock
from helpers import tmp_server
from rsched.health import stream
from rsched.health.reads import blocked_fleet
from rsched.health.vocab import (
    BLOCKED_EVENTS,
    EVENTS,
    INCIDENT,
    STANDING,
    STANDING_EVENTS,
    Event,
    kind,
    subject_kind,
)

#: What each event's `routine` field holds, where it is no routine or conversation.
NO_ROUTINE = {
    "lane_fire_refused": "lane", "lane_fire_paused": "lane", "lane_fire_missed": "lane",
    "lane_chain_stopped": "lane", "scheduler_tick_error": "item", "commit_failed": "repo",
    "backup_stale": "instance", "migration_expired": "instance",
    "migration_due_soon": "instance", "postdeploy_failed": "instance",
    "lane_chain_done": "lane", "boot_reaped": "item", "library_doc_unreadable": "item",
    "git_lock_cleared": "repo", "git_setting_ignored": "repo",
    "seed_declarations_stale": "instance",
    "hook_stream_diverged": "instance",
}

#: The events whose writer latches to one row a day while one fact holds, with the latch's home. A
#: count over these rows measures how long the daemon was up, not how bad the condition is.
LATCHED = {
    "backup_stale": "daemon/watches/backup",
    "migration_due_soon": "daemon/watches/migration_deadlines",
    "migration_expired": "daemon/watches/migration_deadlines",
    "obligation_overdue": "daemon/watches/owed",
    "answer_undelivered": "daemon/watches/owed",
    "process_overhead_high": "measures/overhead_alarm",
    "data_heavy": "daemon/watches/data_held",
}

#: The events whose every row is a distinct thing that happened. `scheduler_tick_error` is filed
#: once per failure episode and `postdeploy_failed` once per process, so both are countable.
COUNTED = {
    "fire_refused", "lane_fire_refused", "fire_paused", "lane_fire_paused", "oneshot_skipped",
    "lane_chain_stopped", "lane_chain_member_skipped", "scheduler_tick_error",
    "finish_gate_failed", "commit_failed", "item_dropped_live",
    "model_chain_exhausted", "postdeploy_failed", "fire_missed", "lane_fire_missed",
}


def test_every_blocked_event_is_classified_by_what_its_writer_does():
    """A new blocked event is a decision made here: does its writer latch while a condition holds,
    or file one row per occurrence? Suppressing or summing the wrong one misstates the fleet."""
    assert set(LATCHED) | COUNTED == set(BLOCKED_EVENTS)
    assert {name: kind(name) for name in BLOCKED_EVENTS} == (
        dict.fromkeys(LATCHED, STANDING) | dict.fromkeys(COUNTED, INCIDENT))
    assert set(LATCHED) == STANDING_EVENTS


def test_a_name_the_table_does_not_carry_is_an_incident():
    assert kind("not_an_event") == INCIDENT


def test_every_blocked_row_says_what_its_subject_is(tmp_path, monkeypatch):
    """A lane id can look like a slug, so the row carries the kind and no reader has to keep a list
    of event names."""
    hold_clock(monkeypatch, stream)
    assert {n: subject_kind(n) for n in EVENTS} == {
        n: NO_ROUTINE.get(n, "routine") for n in EVENTS}
    server = tmp_server(tmp_path, create=False)
    write_health(server.routines_home,
                 [{"event": name, "routine": "x", "ts": ago(1)} for name in BLOCKED_EVENTS])
    assert {r["event"]: r["subject_kind"] for r in blocked_fleet(server)["rows"]} == {
        n: subject_kind(n) for n in BLOCKED_EVENTS}


@pytest.mark.parametrize(("declared", "refusal"), [
    ({"subject": "lanes"}, "subject kind"),
    ({"standing": True}, "must be blocked work"),
    ({"blocked": "it did not run", "cooldown_h": 12}, "never cooled down"),
])
def test_an_event_that_contradicts_itself_is_refused_at_declaration(declared, refusal):
    """Only a blocked row has a magnitude to put a unit on, and the blocked fold reads that
    magnitude off the rows, so a suppressed one would make the fleet look less stuck than it is."""
    with pytest.raises(ValueError, match=refusal):
        Event("doc", **declared)
