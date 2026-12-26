"""What one slow request leaves behind: an entry in the ring, a warning in the log, and a `slow`
row in the trace store, the only one of the three that outlives the process. The threshold is
crossed by a clock the test moves inside the handler, so no request here is slow because the
machine was.
"""

from __future__ import annotations

import collections
import logging
import re
from types import SimpleNamespace

import pytest

from helpers import idle_socket, tmp_server
from rsched.web.diagnostics import phases, slow_requests
from rsched.web.diagnostics.stall_watch import SLOW_REQUEST_S
from servers import authed_client, make_test_server
from web_doubles import SteppedClock, trace_rows


@pytest.fixture
def stalling(tmp_path, monkeypatch):
    """(client, clock) over the real app plus `GET /api/zz-stall`, which takes 3 s of the test's
    clock. No watcher samples it; `test_stall_watch` holds that half."""
    clock = SteppedClock()
    monkeypatch.setattr(slow_requests, "time", clock)
    monkeypatch.setattr(phases, "time", clock)
    with authed_client(make_test_server(tmp_path)) as c:
        c.app.state.slow_watch = None

        @c.app.get("/api/zz-stall")
        def stall() -> dict:
            clock.advance(3.0)
            return {"ok": True}

        yield c, clock


def test_a_slow_request_is_kept_logged_and_written_down(stalling, caplog):
    """The daemon restarts for its own releases, so the ring alone could not answer next morning
    which endpoint was slow; the row sits beside the browser's own for the same endpoint, told
    apart by its view, so a reader can subtract one from the other."""
    client, _clock = stalling
    with caplog.at_level(logging.WARNING, logger="rsched.web"):
        client.get("/api/zz-stall")
    served = client.get("/api/debug/slow").json()
    assert served["slow_request_s"] == SLOW_REQUEST_S
    (entry,) = served["requests"]
    assert (entry["method"], entry["path"], entry["seconds"]) == ("GET", "/api/zz-stall", 3.0)
    assert (entry["app_ms"], entry["pre_ms"], entry["dominant"]) == (3000.0, 0.0, "app")
    assert "slow request: GET /api/zz-stall took 3.0s" in caplog.text
    (row,) = trace_rows(client.app.state.server)
    assert (row["kind"], row["view"], row["target"]) == ("slow", "server", "/api/zz-stall")
    assert row["detail"].startswith("3000ms, GET, in_flight 0, mostly app (pre 0.0ms app 3000.0ms")


def test_a_request_under_the_threshold_leaves_nothing(stalling):
    client, clock = stalling
    client.app.state.slow_request_s = 3.01
    client.get("/api/zz-stall")
    assert client.get("/api/debug/slow").json()["requests"] == []
    assert trace_rows(client.app.state.server) == []
    clock.advance(60.0)                                  # time between requests is nobody's


def test_the_in_flight_count_returns_to_zero(stalling):
    client, _clock = stalling
    client.get("/api/zz-stall")
    assert client.get("/api/debug/threads").json()["in_flight"] == 1      # this very request


def test_a_live_stream_is_never_counted_as_slow(stalling):
    """A stream is slow by design, and counting it would bury the real entries. The socket passes
    a threshold of zero and leaves no entry, while the ticket mint beside it does."""
    client, _clock = stalling
    client.app.state.slow_request_s = 0.0
    ticket = client.post("/api/stream-ticket").json()["ticket"]
    idle_socket(client, f"/api/events?ticket={ticket}")
    paths = [e["path"] for e in client.get("/api/debug/slow").json()["requests"]]
    assert "/api/stream-ticket" in paths
    assert "/api/events" not in paths


def test_no_record_of_a_slow_request_carries_a_credential_or_a_query(stalling, caplog):
    """A query string can hold what somebody typed, and the headers hold the bearer."""
    client, _clock = stalling
    with caplog.at_level(logging.WARNING, logger="rsched.web"):
        client.get("/api/zz-stall?q=typed-words", headers={"Cookie": "pass=cookie-value"})
    logged = [r.getMessage() for r in caplog.records if r.name == "rsched.web"]
    kept = str([*client.app.state.slow_requests, *trace_rows(client.app.state.server), *logged])
    assert "/api/zz-stall" in kept
    for private in ("typed-words", "cookie-value", client.headers["Authorization"]):
        assert private not in kept


# ---- the row's `detail`, which readers outside this repo parse --------------------------------

BARE = {"path": "/api/items", "method": "GET", "seconds": 7.61, "in_flight": 3, "sample": "",
        "dominant": ""}
SPANS = {"pre_ms": 10.0, "app_ms": 7500.0, "send_ms": 100.0}


@pytest.mark.parametrize(("extra", "detail"), [
    ({}, "7610ms, GET, in_flight 3"),
    (SPANS | {"dominant": "app"},
     "7610ms, GET, in_flight 3, mostly app (pre 10.0ms app 7500.0ms send 100.0ms)"),
    # no word is no reason to drop the numbers: the row would read like one nothing measured
    ({"pre_ms": 0.2, "app_ms": 0.1, "first_byte_ms": 7600.0},
     "7610ms, GET, in_flight 3, unattributed (pre 0.2ms app 0.1ms first_byte 7600.0ms)"),
    ({"sample": "20261122-170000-001.json"},
     "7610ms, GET, in_flight 3, sample 20261122-170000-001.json"),
    (SPANS | {"dominant": "app", "sample": "s.json"},
     "7610ms, GET, in_flight 3, mostly app (pre 10.0ms app 7500.0ms send 100.0ms), sample s.json"),
])
def test_a_clause_is_only_ever_added_after_the_ones_readers_parse(tmp_path, extra, detail):
    """`<n>ms` first and `in_flight <n>` are matched by anchored patterns elsewhere, and a row
    whose shape moved is dropped there in silence."""
    state = SimpleNamespace(slow_requests=collections.deque(), server=tmp_server(tmp_path))
    slow_requests.record_slow_request(state, BARE | extra)
    (row,) = trace_rows(state.server)
    assert row["detail"] == detail
    assert re.match(r"^\d+ms", detail)
    assert re.search(r"in_flight (\d+)", detail)[1] == "3"
