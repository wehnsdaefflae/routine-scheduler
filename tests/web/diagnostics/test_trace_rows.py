"""The console's trace store, as the browser writes it through `POST /api/ui-trace`: which rows are
kept, what each one says about WHEN it happened, and how long the store holds them. The clock is
the test's and the server's own slow-request rows are off, so the rows on disk are exactly the ones
the test sent, however long the machine took to serve them.
"""

from __future__ import annotations

import datetime as dt
import math
from types import SimpleNamespace

import pytest

from helpers import tmp_server
from rsched.web.diagnostics import trace_store
from rsched.web.diagnostics.trace_store import (
    KEEP_DAYS,
    MAX_FIELD,
    MAX_TS_LAG_S,
    MAX_TS_LEAD_S,
    record_server_trace,
    traces_dir,
)
from rsched.web.diagnostics.traces import KINDS, MAX_BATCH
from servers import authed_client, make_test_server
from web_doubles import trace_rows

#: A second before midnight UTC: the store's day turns under any test that let the clock run.
NOW = dt.datetime(2026, 10, 21, 23, 59, 59, 250_000, tzinfo=dt.UTC)


class FrozenDatetime(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    monkeypatch.setattr(trace_store, "dt", SimpleNamespace(
        datetime=FrozenDatetime, timedelta=dt.timedelta, UTC=dt.UTC))


@pytest.fixture
def client(tmp_path):
    with authed_client(make_test_server(tmp_path)) as c:
        c.app.state.slow_request_s = math.inf
        yield c


def _iso(offset_s: float) -> str:
    """A browser stamp `offset_s` from now; negative is the ordinary case, queued then flushed."""
    return (NOW + dt.timedelta(seconds=offset_s)).isoformat(timespec="milliseconds")


def _post(client, *events: dict) -> int:
    answer = client.post("/api/ui-trace", json={"events": list(events)})
    assert answer.status_code == 200, answer.text
    return answer.json()["recorded"]


def test_every_known_kind_is_stored_and_any_other_is_dropped(client):
    """The store never grows a kind nobody reads: a stranger costs its own row, not the batch."""
    sent = [{"kind": kind, "view": "run", "target": f"/{kind}", "detail": "2400ms, status 200"}
            for kind in KINDS]
    assert _post(client, {"kind": "bogus", "view": "x"}, *sent, {"kind": "timing"}) == len(KINDS)
    rows = trace_rows(client.app.state.server)
    assert [{k: row[k] for k in ("kind", "view", "target", "detail")} for row in rows] == sent


def test_an_empty_batch_writes_nothing_and_an_oversized_one_is_refused(client):
    assert _post(client) == 0
    too_many = client.post("/api/ui-trace",
                           json={"events": [{"kind": "nav"}] * (MAX_BATCH + 1)})
    assert too_many.status_code == 422
    assert trace_rows(client.app.state.server) == []


def test_every_text_field_is_cut_so_no_free_text_grows_the_store(client):
    _post(client, {"kind": "error", "view": "v" * 500, "target": "t" * 500, "detail": "X" * 500})
    (row,) = trace_rows(client.app.state.server)
    assert [len(row[k]) for k in ("view", "target", "detail")] == [MAX_FIELD] * 3


def test_a_batch_keeps_the_interval_between_its_events(client):
    """Two clicks 4 s apart that arrive in one flush stay 4 s apart: `received` is the batch's,
    `ts` each event's own."""
    click = {"kind": "click", "view": "questions", "target": "dismiss all 2"}
    assert _post(client, click | {"ts": _iso(-4.5)}, click | {"ts": _iso(-0.5)}) == 2
    first, second = trace_rows(client.app.state.server)
    assert [first["ts"], second["ts"]] == [_iso(-4.5), _iso(-0.5)]
    assert first["ts_src"] == second["ts_src"] == "client"
    assert first["received"] == second["received"] == _iso(0)


@pytest.mark.parametrize("offset_s", [-MAX_TS_LAG_S, -30, -1, 0, 1, MAX_TS_LEAD_S])
def test_a_credible_client_stamp_is_kept(tmp_path, offset_s):
    """A clock a second off, and any queue lag up to the bound, is trusted."""
    server = tmp_server(tmp_path)
    assert trace_store.append(server, [{"kind": "nav", "ts": _iso(offset_s)}]) == 1
    (row,) = trace_rows(server)
    assert (row["ts"], row["ts_src"]) == (_iso(offset_s), "client")


@pytest.mark.parametrize("sent", [
    _iso(-86400),                   # a day stale: a queue cannot hold that, a clock can
    _iso(-MAX_TS_LAG_S - 1),
    _iso(MAX_TS_LEAD_S + 1),        # an event from the future is only ever a wrong clock
    "not-a-time",
    "2026-10-21T23:59:59",          # naive: a wall clock somewhere, no instant at all
    "x" * 60,
])
def test_an_implausible_client_stamp_falls_back_visibly(tmp_path, sent):
    """The row stays usable on the server's time, says it fell back, and keeps the claim so a
    wrong clock can be measured."""
    server = tmp_server(tmp_path)
    trace_store.append(server, [{"kind": "click", "target": "run self-audit now", "ts": sent}])
    (row,) = trace_rows(server)
    assert row["ts"] == row["received"] == _iso(0)
    assert (row["ts_src"], row["ts_claimed"]) == ("skew", sent[:trace_store.MAX_TS_CHARS])
    assert row["target"] == "run self-audit now"


def test_a_record_with_no_client_stamp_is_the_servers_own(client):
    """A client that sends no time, and every row the server writes itself, say `server`."""
    _post(client, {"kind": "nav", "view": "log"})
    record_server_trace(client.app.state.server, kind="stream-close", target="uir:1", detail="end")
    rows = trace_rows(client.app.state.server)
    assert [(r["ts"], r["received"], r["ts_src"]) for r in rows] == [(_iso(0), _iso(0), "server")] * 2


def test_the_day_file_follows_the_server_clock(tmp_path):
    """Pruning compares file names to the server's clock, so a wrong browser clock must not choose
    the file: it could name one that is pruned at once, or never."""
    server = tmp_server(tmp_path)
    trace_store.append(server, [{"kind": "nav", "ts": _iso(30)}, {"kind": "nav", "ts": _iso(-86400)}])
    assert [p.name for p in traces_dir(server).glob("*")] == ["20261021.jsonl"]


def test_a_write_drops_the_days_past_the_window_and_only_those(tmp_path):
    server = tmp_server(tmp_path)
    days = [(NOW - dt.timedelta(days=back)).strftime("%Y%m%d") for back in range(KEEP_DAYS + 3)]
    traces_dir(server).mkdir()
    for day in days:
        (traces_dir(server) / f"{day}.jsonl").write_text("{}\n", encoding="utf-8")
    trace_store.append(server, [{"kind": "nav"}])
    assert sorted(p.stem for p in traces_dir(server).glob("*")) == sorted(days[:KEEP_DAYS + 1])


def test_a_store_that_cannot_be_written_never_takes_its_caller_down(tmp_path):
    server = tmp_server(tmp_path)
    traces_dir(server).write_text("a file where the directory should be", encoding="utf-8")
    assert trace_store.append(server, [{"kind": "nav"}]) == 0
