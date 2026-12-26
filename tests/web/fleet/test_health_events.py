"""`GET /api/health/events`: the instance's health stream itself, newest first and bounded, for the
reader who would otherwise open the ever-growing file.
"""

from __future__ import annotations

import pytest

from rsched.core.paths import append_jsonl

ROWS = [
    {"ts": "2026-10-23T09:00:00+02:00", "event": "fire_refused", "routine": "alpha",
     "run_id": "", "detail": "the routine was still active"},
    {"ts": "2026-10-23T10:00:00+02:00", "event": "run_finished", "routine": "beta",
     "run_id": "beta:20261023-100000", "detail": "ok"},
    {"ts": "2026-10-23T15:00:00+02:00", "event": "lane_chain_stopped", "routine": "alpha",
     "run_id": "", "detail": "member failed"},
]


@pytest.fixture
def client(api_client):
    c, tmp = api_client
    for row in ROWS:
        append_jsonl(tmp / "routines" / ".control" / "health-events.jsonl", row)
    return c


@pytest.mark.parametrize(("query", "events", "total"), [
    ("", ["lane_chain_stopped", "run_finished", "fire_refused"], 3),
    ("?limit=1", ["lane_chain_stopped"], 3),
    ("?routine=alpha", ["lane_chain_stopped", "fire_refused"], 2),
    ("?event=run_finished", ["run_finished"], 1),
    ("?routine=alpha&event=run_finished", [], 0),
])
def test_the_newest_events_that_match_are_served_with_the_count_of_all(client, query, events,
                                                                      total):
    """The count is what tells a bounded answer from a complete one. An event no other surface
    carries, like a finished run, is served like the rest."""
    body = client.get(f"/api/health/events{query}").json()
    assert [e["event"] for e in body["events"]] == events
    assert body["total"] == total


def test_an_event_is_served_with_its_time_and_its_detail(client):
    newest = client.get("/api/health/events?limit=1").json()
    assert newest["limit"] == 1
    assert (newest["events"][0]["ts"], newest["events"][0]["detail"]) == (
        "2026-10-23T15:00:00+02:00", "member failed")


@pytest.mark.parametrize("limit", [0, 100000])
def test_a_limit_out_of_bounds_is_refused_rather_than_clamped(client, limit):
    assert client.get(f"/api/health/events?limit={limit}").status_code == 422


def test_an_instance_that_never_wrote_an_event_answers_empty(api_client):
    client, _ = api_client
    body = client.get("/api/health/events").json()
    assert (body["events"], body["total"]) == ([], 0)
