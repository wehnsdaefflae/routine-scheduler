"""Whom a row of the hook stream concerns: a routine, or one of the two queues a person drains. A
report's later rows are all addressed to triage, so they are attributed through the report itself;
a relative address is read through the row's origin; and each recipient falls into one band."""

from __future__ import annotations

import pytest

from helpers import hook_of_row, tmp_server
from rsched.core import memo
from rsched.hooks import mirror
from rsched.hooks.model import Hook, addressee
from rsched.messages.reports import ledger
from rsched.messages.reports.ledger import rows_for
from rsched.readmodels import hook_activity
from rsched.readmodels.hook_recipients import (
    GONE_BAND,
    LIVE_BAND,
    OPERATOR,
    QUEUE_BAND,
    TRIAGE,
    band,
    by_recipient,
    concerns,
    recipients,
)
from servers import authed_client, make_test_server

#: Two filings (one addressed, one to nobody) and a later fact about each, as the ledger holds
#: them; read through the real inverse, so these are the hooks a live stream has.
ROWS = [
    {"id": "R1", "ts": "2026-07-19T21:20:06+02:00", "routine": "a", "run_id": "a:1",
     "title": "t", "detail": "d"},
    {"id": "R2", "ts": "2026-07-20T10:00:00+02:00", "routine": "a", "run_id": "a:2",
     "title": "t", "detail": "d", "target": "b"},
    {"id": "R2", "event": "delivered", "ts": "2026-07-23T10:00:00+02:00", "run_id": "b:1"},
    {"id": "R1", "event": "superseded", "ts": "2026-07-24T10:00:00+02:00", "by": "R4",
     "to": "b"},
]


def _stream() -> list[Hook]:
    return [hook_of_row(row) for row in ROWS]


def test_a_later_fact_about_a_report_is_attributed_to_whom_the_report_concerns():
    """All four rows are addressed to triage or to `b`. The delivery names nobody and is read
    through its filing; the supersession says `to` itself; without the filings the delivery is
    triage's rather than somebody's guess."""
    stream = _stream()
    assert [concerns(h, recipients(stream)) for h in stream] == [TRIAGE, "b", "b", "b"]
    assert [concerns(h) for h in stream] == [TRIAGE, "b", TRIAGE, "b"]
    groups = by_recipient(stream)
    assert {who: [h.id for h in rows] for who, rows in groups.items()} == {
        TRIAGE: ["R1"], "b": ["R2", "R2", "R1"]}


@pytest.mark.parametrize(("source", "to", "who"), [
    pytest.param("injection", addressee("routine", "c"), "c", id="a-routine-by-name"),
    pytest.param("injection", "run:c:20261122-090000", "c", id="the-routine-of-a-run"),
    pytest.param("reminder", "self", "alpha", id="a-run-to-itself"),
    pytest.param("runtree", "parent", "alpha", id="a-hand-back-upwards"),
    pytest.param("runtree", addressee("child", "D266"), "alpha", id="a-hand-back-downwards"),
    pytest.param("item", "operator", OPERATOR, id="a-persons-queue"),
    pytest.param("item", "triage", TRIAGE, id="nobodys"),
])
def test_a_row_is_attributed_by_its_addressee_and_a_relative_one_by_its_origin(source, to, who):
    """`self`, `parent` and `child` name no routine by design. A row addressed to nobody is not
    handed to the routine it came from: that would hide it from the queue a person drains."""
    row = Hook(id="x", source=source, addressee=to, origin={"routine": "alpha"}, ts="t")
    assert concerns(row) == who
    assert by_recipient([*_stream(), row])[who][-1] == row


def test_a_relative_row_without_an_origin_is_triage():
    """It still has to land where somebody looks."""
    assert concerns(Hook(id="x", source="runtree", addressee="parent", origin={}, ts="t")) == TRIAGE


def test_a_one_shots_lifecycle_row_is_still_read_off_its_addressee():
    """A one-shot also ends with a later row carrying an `event`; read as a report's, it would go to
    triage instead of the routine it was armed for."""
    fired = Hook(id="s1", source="schedule_once", trigger={"kind": "send", "event": "fired"},
                 addressee=addressee("routine", "d"), payload={"event": "fired"},
                 delivery="next_prompt", disposition="settled", origin={}, ts="t")
    assert concerns(fired, {"s1": "wrong"}) == "d"


@pytest.mark.parametrize("row", ROWS, ids=[f"{r['id']}-{r.get('event') or 'filing'}"
                                           for r in ROWS])
def test_a_ledger_row_survives_the_trip_through_the_stream(row):
    """The reader adds a reading and changes no row, so every shape the ledger holds comes back as
    it was."""
    assert rows_for(hook_of_row(row)) == row


def test_a_recipient_is_a_queue_a_routine_or_gone():
    """The queues a person drains stand apart, and a recipient the fleet no longer holds is one
    whose rows nothing will read. A caller that names no fleet has not said it is empty."""
    fleet = {"alpha"}
    assert [band(who, fleet) for who in (TRIAGE, OPERATOR, "alpha", "ghost")] == [
        QUEUE_BAND, QUEUE_BAND, LIVE_BAND, GONE_BAND]
    assert band("ghost") == band("ghost", set()) == LIVE_BAND


def _inject(server, *, run_id="alpha:20261122-090000", turn=4, routine="alpha") -> None:
    mirror.record_injection(server.routines_home, run_id=run_id, turn=turn, via="web",
                            text="look at the gate", routine=routine)
    memo.reset()


def test_the_fold_bands_every_recipient_and_counts_each_band(tmp_path):
    """Recipients and rows per band, with every row still accounted for."""
    server = tmp_server(tmp_path)
    _inject(server)
    _inject(server, run_id="ghost:20261122-090000", turn=4, routine="ghost")
    ledger.filed(server.routines_home, report_id="R1", routine="alpha",
                     run_id="alpha:20261122-090000", title="t", detail="d")
    memo.reset()

    whole = hook_activity.whole_stream(server, {"alpha"})
    rows = {row["recipient"]: row for row in whole["rows"]}

    assert rows["triage"]["band"] == QUEUE_BAND
    assert rows["alpha"]["band"] == LIVE_BAND
    assert rows["ghost"]["band"] == GONE_BAND
    assert whole["bands"] == {"queue": {"recipients": 1, "rows": 1},
                              "live": {"recipients": 1, "rows": 1},
                              "gone": {"recipients": 1, "rows": 1}}
    assert whole["covered"] == whole["total"] == 3


def test_a_fleet_change_is_not_served_from_the_streams_memo(tmp_path):
    """The fold is kept while the stream's file stands still, and a deleted routine is exactly what
    stops writing to it, so the fleet is part of the key."""
    server = tmp_server(tmp_path)
    _inject(server)
    memo.reset()

    assert hook_activity.whole_stream(server, {"alpha"})["rows"][0]["band"] == LIVE_BAND
    # the same unchanged stream, read against a fleet that no longer holds alpha
    assert hook_activity.whole_stream(server, {"beta"})["rows"][0]["band"] == GONE_BAND


def test_the_route_judges_the_bands_against_the_installed_routines(tmp_path, make_routine):
    """One routine this home holds and one it does not: a route that passed no fleet would call both
    live."""
    make_routine("alpha")                 # a routine this home really holds
    server = make_test_server(tmp_path)
    _inject(server)                                                   # alpha's own run
    _inject(server, run_id="ghost:20261122-090000", routine="ghost")  # a run of nothing
    memo.reset()
    with authed_client(server) as client:
        payload = client.get("/api/hook-activity").json()

    bands = payload["whole_stream"]["bands"]
    assert set(bands) == {"queue", "live", "gone"}
    assert all({"recipients", "rows"} == set(b) for b in bands.values())
    rows = {row["recipient"]: row["band"] for row in payload["whole_stream"]["rows"]}
    assert rows == {"alpha": "live", "ghost": "gone"}
    assert bands["live"] == {"recipients": 1, "rows": 1}
    assert bands["gone"] == {"recipients": 1, "rows": 1}
