"""Does the condition behind a blocked-work row still hold now? Each is asked of the reader that
decides it, and what cannot be told is never taken for over."""

import json
from types import SimpleNamespace

import pytest

from health_rows import write_health
from held_clock import ago, hold_clock
from helpers import tmp_server
from rsched.fleet import lanes
from rsched.health import stream
from rsched.health.reads import blocked_fleet
from rsched.readmodels.backup_state import Verdict
from rsched.readmodels.health import conditions
from rsched.readmodels.health.conditions import checker
from rsched.readmodels.health.operator_blocks import annotate


@pytest.fixture
def server(tmp_path, monkeypatch):
    hold_clock(monkeypatch, conditions, stream)
    return tmp_server(tmp_path)


def _judged(server, *rows: tuple[str, str]) -> dict:
    """The blocked-work payload over one standing row per (event, routine), conditions asked."""
    write_health(server.routines_home, [
        {"event": event, "routine": routine, "run_id": "", "ts": ago(2), "detail": "x"}
        for event, routine in rows])
    return annotate(blocked_fleet(server), still_holds=checker(SimpleNamespace(server=server)))


def test_an_obligation_met_since_resolves_its_row(server):
    """And no longer counts as standing; the routine that still owes keeps its row."""
    since = ago(days=20)[:10]
    for slug, owed in (("still-owes", [{"id": "b1", "text": "do it", "quote": "do it",
                                        "since": since}]), ("paid-up", [])):
        state = server.routines_home / slug / "state"
        state.mkdir(parents=True)
        (state / "obligations.json").write_text(json.dumps({"updated": since, "open": owed}),
                                                encoding="utf-8")
    payload = _judged(server, ("obligation_overdue", "still-owes"),
                      ("obligation_overdue", "paid-up"))
    by = {r["subject"]: r for r in payload["rows"]}
    assert not by["still-owes"].get("resolved")
    assert by["paid-up"]["resolved"] is True
    assert payload["standing_rows"] == 1


def test_overhead_is_over_once_the_recipe_it_judged_is_gone(server):
    """A revised recipe with no measured run has no reading, and the alarm would not file on it."""
    (server.routines_home / "busy").mkdir()
    payload = _judged(server, ("process_overhead_high", "busy"))
    assert payload["rows"][0]["resolved"] is True
    assert payload["standing_rows"] == 0


@pytest.mark.parametrize(("state", "holds"), [("stale", True), ("ok", False), ("unknown", None)])
def test_a_backup_is_current_only_when_the_watch_reads_it_so(server, state, holds):
    """The watch's kept verdict, and an unknown one is no answer; neither is a missing watch."""
    watch = SimpleNamespace(current=lambda: Verdict(state, "x"))
    app = SimpleNamespace(server=server, scheduler=SimpleNamespace(backup=watch))
    assert checker(app)("backup_stale", "") is holds
    assert checker(SimpleNamespace(server=server))("backup_stale", "") is None


def test_a_lane_that_names_no_missing_member_any_more_is_corrected(server):
    """The membership is what the operator corrects, so the lanes as they stand decide."""
    holds = checker(SimpleNamespace(server=server))
    assert holds("lane_chain_member_skipped", "ghost") is False
    lanes.create(server.routines_home, name="nightly", members=[{"slug": "ghost"}])
    assert holds("lane_chain_member_skipped", "ghost") is True


def test_a_condition_with_no_reader_cannot_be_told(server):
    """Nor can an answer's pickup without the scheduler that knows the next fires."""
    holds = checker(SimpleNamespace(server=server))
    assert holds("commit_failed", "alpha") is holds("answer_undelivered", "alpha") is None
