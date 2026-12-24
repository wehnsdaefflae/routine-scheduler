"""The daemon's self-observation: thread stacks, threadpool tokens, in-flight and slow
requests — read-only, operator-token only (web/system/api_debug.py + the timing middleware in app.py)."""

from __future__ import annotations

import json
import logging
import re
import time

import pytest
from fastapi.testclient import TestClient

from helpers import idle_socket
from rsched.web.app import create_app
from rsched.web.diagnostics.api_traces import traces_dir
from servers import authed_client, make_test_server


@pytest.fixture
def client(tmp_path, make_routine):
    make_routine(slug="dbg")
    with authed_client(make_test_server(tmp_path)) as c:
        yield c


def test_threads_names_this_process_stacks_and_the_threadpool(client):
    r = client.get("/api/debug/threads")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["in_flight"] >= 1                      # this very request is in flight
    assert body["threadpool"]["total_tokens"] >= 1
    assert body["threadpool"]["borrowed_tokens"] >= 0
    names = {t["name"] for t in body["threads"]}
    assert "MainThread" in names
    # every thread carries frames as "file:line function", innermost last
    for t in body["threads"]:
        assert t["frames"] and all(":" in f for f in t["frames"])


def test_debug_routes_refuse_the_routine_token(tmp_path, make_routine):
    make_routine(slug="dbg2")
    server = make_test_server(tmp_path, routine_token="routine-tok")
    app = create_app(server, with_scheduler=False)
    with TestClient(app) as c:
        c.headers["Authorization"] = "Bearer routine-tok"
        assert c.get("/api/routines").status_code == 200      # the tier reads everything else
        assert c.get("/api/debug/threads").status_code == 403
        assert c.get("/api/debug/slow").status_code == 403


def test_slow_requests_are_recorded_and_logged(client, caplog):
    app = client.app
    app.state.slow_request_s = 0.05                   # the threshold is state, so a test can lower it
    assert client.get("/api/debug/slow").json()["requests"] == []
    with caplog.at_level(logging.WARNING, logger="rsched.web"):
        # a threshold of zero makes any request "slow" — the recording path, not the
        # handler's speed, is what this proves
        app.state.slow_request_s = 0.0
        client.get("/api/lanes")
    slow = client.get("/api/debug/slow").json()
    assert slow["slow_request_s"] == 0.0
    paths = [e["path"] for e in slow["requests"]]
    assert "/api/lanes" in paths
    entry = next(e for e in slow["requests"] if e["path"] == "/api/lanes")
    assert entry["method"] == "GET" and entry["seconds"] >= 0 and "ts" in entry
    assert any("slow request: GET /api/lanes" in rec.getMessage() for rec in caplog.records)
    # the in-flight counter returns to zero once nothing is running
    time.sleep(0.05)
    assert client.get("/api/debug/threads").json()["in_flight"] == 1   # only this request


def test_live_streams_are_never_counted_as_slow(client):
    """A stream is slow by design; counting it would bury the real entries. The streams are
    WebSockets, and an http middleware never sees a websocket scope — held open past the
    threshold here, the socket leaves no entry while the ticket mint beside it does."""
    app = client.app
    app.state.slow_request_s = 0.0
    r = client.post("/api/stream-ticket")
    assert r.status_code == 200
    # Held past the threshold through `idle_socket`, which leaves the socket cleanly: the bare
    # `with …: sleep()` form raced starlette's exit stack and failed 8 of 12 parallel runs.
    idle_socket(client, f"/api/events?ticket={r.json()['ticket']}", hold_s=0.05)
    paths = [e["path"] for e in client.get("/api/debug/slow").json()["requests"]]
    assert "/api/stream-ticket" in paths
    assert "/api/events" not in paths


def test_a_slow_request_leaves_a_durable_row_not_only_an_in_ram_one(client):
    """The ring is not evidence: it is 50 entries in a deque that dies with the process, and
    this daemon restarts several times a week for its own releases — while `/api/debug/slow`
    takes the operator's primary token, so no run may read it either. The morning-after
    question ("which endpoint was slow, and was the server or the browser the cost") needs a
    row in the SAME 14-day store the browser's `slow` rows land in, which is what makes the
    two subtractable.
    """
    app = client.app
    app.state.slow_request_s = 0.0
    client.get("/api/lanes")

    rows = [json.loads(ln)
            for p in sorted(traces_dir(app.state.server).glob("*.jsonl"))
            for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    mine = [r for r in rows if r.get("kind") == "slow" and r.get("target") == "/api/lanes"]
    assert mine, rows
    row = mine[0]
    # the SERVER side is distinguishable from the browser's, so a reader can subtract them
    assert row["view"] == "server", row
    # and it keeps the leading "<n>ms" shape every existing reader of this kind parses
    assert re.match(r"\d+ms,", row["detail"]), row
    assert "in_flight" in row["detail"], row
