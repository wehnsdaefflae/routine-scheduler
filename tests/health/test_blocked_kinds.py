"""Which blocked-work events are STANDING CONDITIONS, and which are INCIDENTS (R3418)."""

import pytest

from helpers import tmp_server
from rsched.health.log import log_health_event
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

#: The writers that latch to one row a day (or one per latch window) while one fact holds, with
#: where the latch lives. A `count` over these rows measures daemon uptime, not severity.
LATCHED_BY_THE_DAY = {
    "backup_stale": "daemon/watches/backup `_last_filed` — at most once a day while it holds",
    "migration_due_soon": "daemon/watches/migration_deadlines — one row a day while the deadline stands",
    "migration_expired": "daemon/watches/migration_deadlines — one row a day while the deadline stands",
    "obligation_overdue": "daemon/watches/owed — one row per routine per day",
    "answer_undelivered": "daemon/watches/owed — one row per routine or conversation per day",
    "process_overhead_high": "engine/overhead_alarm LATCH_HOURS = 24, read back off the stream",
}

#: Events whose every row is a distinct thing that happened, so counting them is counting facts.
#: `scheduler_tick_error` is the one that looks latched and is not: `tickguard` files one row per
#: failure EPISODE, not per day it lasts. `postdeploy_failed`
#: is once per process by construction — each boot that served the wrong build is its own fact.
COUNTABLE_INCIDENTS = (
    "fire_refused", "lane_fire_refused", "fire_paused", "lane_fire_paused", "oneshot_skipped",
    "lane_chain_stopped", "lane_chain_member_skipped", "scheduler_tick_error",
    "finish_gate_failed", "commit_failed", "item_dropped_live",
    "model_chain_exhausted", "postdeploy_failed", "fire_missed", "lane_fire_missed",
)


def test_every_standing_name_is_a_blocked_event():
    """The fold keeps only `BLOCKED_EVENTS`, so a name that drifted out of that set could never
    reach a row — the classification would then classify nothing, silently, exactly what
    `test_operator_blocks` guards its own names against.
    """
    assert set(STANDING_EVENTS) - set(BLOCKED_EVENTS) == set()
    for name in STANDING_EVENTS:
        assert name in BLOCKED_EVENTS, name


def test_the_writers_that_latch_by_the_day_are_standing():
    """Each of these files one row a day while ONE fact holds — so the row count is uptime."""
    for name, why in LATCHED_BY_THE_DAY.items():
        assert kind(name) == STANDING, f"{name} is latched: {why}"


def test_what_happens_once_per_occurrence_stays_countable():
    """Doctrine 2's case, which this change must not touch: an incident that happened twice is
    two facts, so its magnitude stays a count and suppressing one would understate the fleet.
    """
    for name in COUNTABLE_INCIDENTS:
        assert kind(name) == INCIDENT, name
        assert name not in STANDING_EVENTS, name


def test_kind_answers_for_every_blocked_event():
    """No third kind, and no unclassified event: a new name in `BLOCKED_EVENTS` is a decision
    someone has to make here, not a default they can drift into.
    """
    assert set(LATCHED_BY_THE_DAY) | set(COUNTABLE_INCIDENTS) == set(BLOCKED_EVENTS), (
        "a BLOCKED_EVENTS name is unclassified here — decide whether its writer latches while "
        "a condition holds (standing) or files one row per occurrence (incident)")
    for name in BLOCKED_EVENTS:
        assert kind(name) in (INCIDENT, STANDING), name
    assert set(STANDING_EVENTS) == set(LATCHED_BY_THE_DAY)


def test_an_unknown_event_is_not_silently_standing():
    """A name the fold never carries reads as an incident, the kind whose magnitude is a count —
    the reading that was true for every event before this split.
    """
    assert kind("not_an_event") == INCIDENT


def test_every_blocked_row_says_what_its_subject_is(tmp_path):
    """A lane id can look like a slug, so the row carries the kind and no reader has to keep a
    list of event names."""
    assert {n: subject_kind(n) for n in EVENTS} == {
        n: NO_ROUTINE.get(n, "routine") for n in EVENTS}
    server = tmp_server(tmp_path, create=False)
    for event in BLOCKED_EVENTS:
        log_health_event(server.routines_home, event, routine="x", run_id="", detail="d")
    rows = blocked_fleet(server)["rows"]
    assert {r["event"]: r["subject_kind"] for r in rows} == {
        n: subject_kind(n) for n in BLOCKED_EVENTS}


def test_a_subject_kind_outside_the_vocabulary_is_refused():
    with pytest.raises(ValueError, match="subject kind"):
        Event("doc", subject="lanes")
