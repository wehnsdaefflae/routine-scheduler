"""Which blocked work only the operator can clear: marked row by row, counted by the thing to fix, and
retired once its condition is known to be over."""

import re

import pytest

from health_rows import write_health
from held_clock import ago, hold_clock
from helpers import tmp_server
from rsched.health import stream
from rsched.health.reads import blocked_fleet
from rsched.health.vocab import BLOCKED_EVENTS, STANDING_EVENTS
from rsched.readmodels.health.operator_blocks import OPERATOR_CLEARABLE, RESOLVED, annotate
from rsched.scheduling import pause
from servers import authed_client, make_test_server


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    hold_clock(monkeypatch, stream)


def _row(event: str, routine: str = "", *, hours: float = 1, detail: str = "x") -> dict:
    return {"event": event, "routine": routine, "run_id": "", "ts": ago(hours), "detail": detail}


def test_every_operator_clearable_name_is_a_blocked_event():
    """A name that drifted out of the blocked set could never appear in a row and would count zero
    for ever. Each says what only the operator can do."""
    assert set(OPERATOR_CLEARABLE) <= set(BLOCKED_EVENTS)
    for name, sentence in OPERATOR_CLEARABLE.items():
        assert sentence.strip(), name


@pytest.mark.parametrize("event", [
    "wrong_turn_detected", "process_overhead_high", "finish_gate_failed",    # the run went on
    "fire_refused", "scheduler_tick_error", "model_chain_exhausted", "commit_failed",
    "obligation_overdue", "item_dropped_live", "migration_expired"])          # clears itself
def test_what_goes_on_or_clears_by_itself_waits_for_nobody(event):
    """A badge that is never dark is no badge: a turn the engine re-drives, and what the next fire, a
    later commit or the routine's own run clears, are not the operator's."""
    assert event not in OPERATOR_CLEARABLE


@pytest.mark.parametrize(("event", "words"), [
    ("backup_stale", "unbacked"), ("answer_undelivered", "Decisions page"),
    ("oneshot_skipped", "nothing makes it up"), ("fire_paused", "dropped, not deferred")])
def test_what_no_run_can_do_is_the_operators_with_the_words_for_it(event, words):
    """The backup is a unit of the host, an answer nobody will read needs a hand, and a missed fire is
    skipped: nothing makes it up, so its row says lost and never due."""
    assert words in OPERATOR_CLEARABLE[event]


def test_the_count_is_things_to_fix_and_not_occurrences(tmp_path):
    """A pause that ate eight fires of one routine is one thing to go and lift. The incidents beside it
    keep counting every fire that did not happen."""
    server = tmp_server(tmp_path, create=False)
    write_health(server.routines_home,
                 [_row("fire_paused", "scheduler-builder", hours=h) for h in range(1, 9)]
                 + [_row("fire_paused", "self-audit", hours=2)])
    payload = annotate(blocked_fleet(server))
    assert (payload["incident_total"], payload["operator_total"]) == (9, 2)


def test_a_row_is_marked_and_says_what_only_the_operator_can_do(tmp_path):
    """The sentence is served, so the console shows a judgement it was not compiled with. Nothing is
    filtered: a block that a run will clear stands beside it unmarked."""
    server = tmp_server(tmp_path, create=False)
    write_health(server.routines_home, [_row("backup_stale"),
                                        _row("commit_failed", "freelance-hunter")])
    payload = annotate(blocked_fleet(server))
    rows = {row["event"]: row for row in payload["rows"]}
    assert (rows["backup_stale"]["operator"], rows["commit_failed"]["operator"]) == (True, False)
    assert payload["operator_total"] == 1
    assert "journalctl" in rows["backup_stale"]["waiting_on_you"]
    assert payload["operator_vocabulary"]["backup_stale"] == rows["backup_stale"]["waiting_on_you"]
    assert "waiting_on_you" not in rows["commit_failed"]


def test_zero_is_the_good_reading_and_is_served(tmp_path):
    """A badge reading an absent key could not tell a healthy instance from a daemon that does not
    answer the question."""
    server = tmp_server(tmp_path, create=False)
    write_health(server.routines_home, [])

    payload = annotate(blocked_fleet(server))

    assert payload["operator_total"] == 0
    assert payload["rows"] == []


@pytest.mark.parametrize("paused", [True, False])
def test_the_route_counts_a_pause_only_while_it_lasts(tmp_path, paused):
    """Once lifted, the row leaves the badge and stays on the panel as history, with what is true
    now."""
    server = make_test_server(tmp_path)
    write_health(server.routines_home, [_row("lane_fire_paused", "grp-7a1c", hours=5)])
    pause.set_paused(server, paused)
    with authed_client(server) as client:
        body = client.get("/api/health/blocked").json()
    [row] = body["rows"]
    assert (body["operator_total"], row["operator"]) == (int(paused), paused)
    assert bool(row.get("resolved")) is not paused
    words = row["waiting_on_you"] if paused else row["resolved_note"]
    assert ("resume scheduling" if paused else "no longer paused") in words


def test_a_condition_that_cannot_be_told_keeps_counting():
    """Only a known no retires a row: an unknown backup verdict is no fresh backup."""
    payload = {"rows": [{"event": "backup_stale", "subject": "", "count": 1}]}
    unknown = annotate(payload, still_holds=lambda _e, _s: None)
    assert unknown["operator_total"] == 1 and not unknown["rows"][0].get("resolved")
    over = annotate(payload, still_holds=lambda _e, _s: False)
    assert over["operator_total"] == 0 and over["rows"][0]["resolved"] is True


def test_every_standing_condition_says_what_resolved_means():
    """A retired row carries the sentence of its event."""
    assert set(RESOLVED) >= STANDING_EVENTS


def test_no_line_the_operator_reads_carries_an_internal_id():
    """It means nothing on the panel these texts are served to."""
    texts = [*BLOCKED_EVENTS.values(), *OPERATOR_CLEARABLE.values(), *RESOLVED.values()]
    assert [t for t in texts if re.search(r"\b[DFR]\d+\b", t)] == []
