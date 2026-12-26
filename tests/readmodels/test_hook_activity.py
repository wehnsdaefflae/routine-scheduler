"""The hook stream read for the whole instance: which one-shots fire next, who spoke into which run,
and whose every row is. A hook ends with a later row about its id, never with an edit, so the
stream is folded first and what is left is ordered. Rows come from the real writers."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from held_clock import NOW, ago, hold_clock
from helpers import tmp_server
from rsched.core import ids, memo
from rsched.hooks import mirror
from rsched.messages.reports import ledger
from rsched.readmodels import hook_activity
from rsched.scheduling import scheduleproj
from rsched.web.app import create_app
from servers import authed_client, make_test_server


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    hold_clock(monkeypatch, hook_activity, ids)


def _request(hook_id: str, *, hours: float, reason: str = "re-check the seat",
             requested_by: str = "ui") -> dict:
    """One armed one-shot's spool record, as `schedule_once` writes it."""
    return {"id": hook_id, "fire_at": ago(-hours), "reason": reason,
            "requested_by": requested_by, "created": ago()}


def _arm(server, hook_id, *, slug="alpha", hours=2.0, **over) -> None:
    scheduleproj.record_armed(server.routines_home, _request(hook_id, hours=hours, **over), slug)
    memo.reset()


def _end(server, hook_id, event) -> None:
    scheduleproj.record_event(server.routines_home, hook_id=hook_id, event=event)
    memo.reset()


def _inject(server, *, via, text="look at the gate", run_id="alpha:20261122-090000",
            turn=4) -> None:
    mirror.record_injection(server.routines_home, run_id=run_id, turn=turn, via=via, text=text,
                            routine="alpha")
    memo.reset()


def _runtree(server, *, delivered, addressee="parent", title="the fold is green",
             run_id="alpha:20261122-090000", turn=7) -> None:
    mirror.record_runtree(server.routines_home, hook_id=f"rt-{turn}", routine="alpha",
                          run_id=run_id, turn=turn, addressee=addressee, title=title,
                          delivered=delivered)
    memo.reset()


@pytest.mark.parametrize("ending", ["fired", "cancelled", "skipped"])
def test_a_one_shot_that_ended_is_never_what_fires_next(tmp_path, ending):
    """Its arming row stands unchanged with a time in the past, so a list over raw rows would show
    every one-shot that ever ended as overdue. A missed one is skipped, which is an ending too."""
    server = tmp_server(tmp_path)
    _arm(server, "so-over", hours=-3)
    _arm(server, "so-live", hours=2)
    _end(server, "so-over", ending)
    [row] = hook_activity.next_fires(server)
    assert (row["hook"], row["overdue"]) == ("so-live", False)


def test_a_one_shot_armed_again_after_its_ending_is_pending_again(tmp_path):
    """The rows are read in stream order: the last word about an id is the one that counts."""
    server = tmp_server(tmp_path)
    _arm(server, "so-1", hours=1)
    _end(server, "so-1", "cancelled")
    _arm(server, "so-1", hours=5)
    [row] = hook_activity.next_fires(server)
    assert row["fires_at"] == ago(-5)


def test_an_armed_one_shot_past_its_instant_is_shown_as_overdue_never_dropped(tmp_path):
    """Its instant has passed and no ending followed: the daemon has not consumed it yet."""
    server = tmp_server(tmp_path)
    _arm(server, "so-late", hours=-5)

    [row] = hook_activity.next_fires(server)

    assert row["hook"] == "so-late" and row["overdue"] is True


def test_the_pending_one_shots_come_soonest_first_with_their_provenance(tmp_path):
    """When, for which routine, why, and who armed it."""
    server = tmp_server(tmp_path)
    _arm(server, "so-later", hours=10, reason="the weekly re-read", requested_by="self-audit")
    _arm(server, "so-sooner", hours=1, reason="re-check the seat", requested_by="ui")

    rows = hook_activity.next_fires(server)

    assert [r["hook"] for r in rows] == ["so-sooner", "so-later"]
    assert rows[0]["routine"] == "alpha" and rows[0]["reason"] == "re-check the seat"
    assert rows[0]["requested_by"] == "ui" and rows[0]["overdue"] is False
    assert rows[1]["fires_at"] > rows[0]["fires_at"]


def test_a_one_shot_beyond_the_horizon_is_not_in_the_window(tmp_path):
    """The horizon bounds the reading, and a wider one shows it."""
    server = tmp_server(tmp_path)
    _arm(server, "so-far", hours=72)

    assert hook_activity.next_fires(server) == []
    assert [r["hook"] for r in hook_activity.next_fires(server, horizon_h=96)] == ["so-far"]


def test_the_whole_stream_fold_accounts_for_every_row_it_read(tmp_path):
    """A source the attribution does not know would show as the gap between the two counts."""
    server = tmp_server(tmp_path)
    _arm(server, "so-live", hours=2)
    _inject(server, via="web-converse")
    _runtree(server, delivered=True)

    whole = hook_activity.whole_stream(server)

    assert whole["total"] == 3
    assert whole["covered"] == whole["total"]


def test_what_was_said_inside_a_run_belongs_to_its_routine(tmp_path):
    """An injection is addressed to a run and a hand-back to `parent`: read off the addressee alone,
    the whole mid-run channel would land in triage."""
    server = tmp_server(tmp_path)
    _inject(server, via="web")
    _runtree(server, delivered=True)

    rows = {row["recipient"]: row for row in hook_activity.whole_stream(server)["rows"]}

    assert set(rows) == {"alpha"}
    assert rows["alpha"]["rows"] == 2
    assert rows["alpha"]["sources"] == {"injection": 1, "runtree": 1}
    assert rows["alpha"]["queue"] is False


def test_the_busiest_recipient_leads(tmp_path):
    """The list answers where the instance's traffic is."""
    server = tmp_server(tmp_path)
    _inject(server, via="web", run_id="alpha:20261122-090000")
    _inject(server, via="web", run_id="alpha:20261122-090000", turn=5)
    _inject(server, via="web", run_id="beta:20261122-090000", turn=6)

    rows = hook_activity.whole_stream(server)["rows"]

    assert [row["recipient"] for row in rows] == ["alpha", "beta"]
    assert [row["rows"] for row in rows] == [2, 1]


def test_a_queue_a_person_drains_is_marked(tmp_path):
    """Triage is no routine, and a reader should not have to recognise a slug that is not one."""
    server = tmp_server(tmp_path)
    ledger.filed(server.routines_home, report_id="R1", routine="alpha",
                     run_id="alpha:20261122-090000", title="t", detail="d")
    memo.reset()

    rows = {row["recipient"]: row for row in hook_activity.whole_stream(server)["rows"]}

    assert rows["triage"]["queue"] is True


def test_a_recipients_newest_stamp_is_its_own_and_not_the_streams(tmp_path, monkeypatch):
    """The column the list is read down says when that recipient last had a row."""
    server = tmp_server(tmp_path)
    _inject(server, via="web", run_id="alpha:20260506-090000")
    hold_clock(monkeypatch, ids, at=NOW + timedelta(hours=2))
    _inject(server, via="web", run_id="beta:20260506-090000")
    newest = {row["recipient"]: row["newest"] for row in hook_activity.whole_stream(server)["rows"]}
    assert newest["alpha"] < newest["beta"]


def test_an_injections_via_is_carried_verbatim_and_rendered_in_words(tmp_path):
    """The channel as it was written, who that is, and the first line of what was said."""
    server = tmp_server(tmp_path)
    _inject(server, via="web-converse", text="stop and read the gate\nsecond line")

    [row] = hook_activity.deliveries(server)

    assert row["via"] == "web-converse"
    assert row["who"] == "you, from the run view's converse box"
    assert row["person"] is True
    assert row["run_id"] == "alpha:20261122-090000" and row["turn"] == 4
    assert row["text"] == "stop and read the gate"


def test_a_machine_channel_is_not_a_person_speaking(tmp_path):
    """A report, a hand-back or an escalation rung is not the operator typing."""
    server = tmp_server(tmp_path)
    _inject(server, via="oversight", text="you are off the brief")

    [row] = hook_activity.deliveries(server)

    assert row["via"] == "oversight" and row["who"] == "an escalation rung"
    assert row["person"] is False


def test_an_unknown_channel_still_reads_rather_than_rendering_blank(tmp_path):
    """The channel set grows, and a row of a newer build must still read."""
    server = tmp_server(tmp_path)
    _inject(server, via="a-newer-channel")

    [row] = hook_activity.deliveries(server)

    assert row["via"] == "a-newer-channel" and row["who"] == "a-newer-channel"


def test_a_run_tree_row_with_an_open_disposition_reads_as_undelivered(tmp_path):
    """`open` on a run-tree row says the inbox write failed and the message never arrived, and this
    row is the only record of that; it is no thread waiting for an answer."""
    server = tmp_server(tmp_path)
    _runtree(server, delivered=False, title="the fold is red")

    [row] = hook_activity.deliveries(server)

    assert row["source"] == "runtree"
    assert row["undelivered"] is True
    assert row["undelivered_note"] == "not delivered — the write failed"
    assert row["text"] == "the fold is red"


def test_a_delivered_run_tree_row_is_not_undelivered_and_names_which_end_spoke(tmp_path):
    """The parent or the child, and neither is a person."""
    server = tmp_server(tmp_path)
    _runtree(server, delivered=True, addressee="child:D305", turn=8)
    _runtree(server, delivered=True, addressee="parent", turn=9)

    rows = hook_activity.deliveries(server)

    assert [r["who"] for r in rows] == ["parent run", "child D305"]
    assert [r["undelivered"] for r in rows] == [False, False]
    assert [r["person"] for r in rows] == [False, False]


def test_the_deliveries_are_newest_first_with_the_streams_order_breaking_a_tie(tmp_path):
    """Stamps are whole seconds, so two rows of one second are told apart by their place in the
    append-only stream."""
    server = tmp_server(tmp_path)
    _inject(server, via="web", text="first", turn=1)
    _runtree(server, delivered=True, title="then this", turn=2)

    rows = hook_activity.deliveries(server)

    assert [r["text"] for r in rows] == ["then this", "first"]
    assert [r["source"] for r in rows] == ["runtree", "injection"]


def test_a_delivery_leaves_the_window_as_the_clock_moves(tmp_path, monkeypatch):
    """The window is cut at every read while the file stands still, and an asked-for one is held to
    the most a reader may have."""
    server = tmp_server(tmp_path)
    _inject(server, via="web")
    hold_clock(monkeypatch, hook_activity, at=NOW + timedelta(hours=30))
    assert hook_activity.deliveries(server) == []
    assert len(hook_activity.deliveries(server, since_h=48)) == 1
    assert hook_activity.activity(server, since_h=10**6)["since_h"] == hook_activity.MAX_SINCE_H


def test_a_one_shot_row_is_never_a_delivery_and_a_delivery_never_a_fire(tmp_path):
    """An armed one-shot was not spoken into a run, and an injection does not fire."""
    server = tmp_server(tmp_path)
    _arm(server, "so-live", hours=1)
    _inject(server, via="web")

    assert [r["source"] for r in hook_activity.deliveries(server)] == ["injection"]
    assert [r["hook"] for r in hook_activity.next_fires(server)] == ["so-live"]


def test_an_empty_stream_is_an_empty_reading(tmp_path):
    """Every reading answers with zeroes, a band included: a missing key and an empty one would read
    alike."""
    server = tmp_server(tmp_path)
    empty_band = {"recipients": 0, "rows": 0}
    assert hook_activity.activity(server) == {
        "horizon_h": 24, "since_h": 24, "next_fires": [], "deliveries": [],
        "whole_stream": {"total": 0, "covered": 0, "rows": [],
                         "bands": {"queue": empty_band, "live": empty_band,
                                   "gone": empty_band}}}


def test_the_route_serves_both_lists(tmp_path):
    """The two windowed lists, with the windows they were cut for."""
    server = tmp_server(tmp_path)
    _arm(server, "so-live", hours=1)
    _inject(server, via="report", text="R12 is yours")
    with authed_client(make_test_server(tmp_path)) as client:
        got = client.get("/api/hook-activity?horizon_h=24&since_h=24")

    assert got.status_code == 200
    payload = got.json()
    assert [r["hook"] for r in payload["next_fires"]] == ["so-live"]
    assert [r["who"] for r in payload["deliveries"]] == ["a report"]
    assert payload["horizon_h"] == 24 and payload["since_h"] == 24


def test_the_route_is_the_operators_not_a_runs(tmp_path):
    """The deliveries carry the first line of everything typed into every run of the instance, which
    no run may read."""
    server = make_test_server(tmp_path, routine_token="routine-tok")
    with TestClient(create_app(server, with_scheduler=False)) as client:
        denied = client.get("/api/hook-activity",
                            headers={"Authorization": "Bearer routine-tok"})
    assert denied.status_code == 403
