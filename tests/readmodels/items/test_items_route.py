"""`GET /api/items`: the maintenance items and the finish summaries as one list, stamped, counted before it is
filtered, with the fleet's own word on who can act."""

from __future__ import annotations

import pytest

from helpers import seed_report, seed_reports
from item_home import item_home, report, row, write_changelog
from rsched.items.records import SELF_AUDIT_SLUG
from rsched.readmodels.items import changelog


@pytest.fixture
def client(api_client, make_routine):
    """Over a finding, a decision, and reports to a routine that runs, to one that is gone and back."""
    c, tmp = api_client
    make_routine("radar")
    home = item_home(tmp)
    seed_report(home / SELF_AUDIT_SLUG, report(
        row("F1", "in_progress", owner="scheduler-builder"), summary="from the stream",
        decisions=(row("D1", options=["a", "b"], owner="operator"),)))
    write_changelog(home, {"ts": "2026-07-28T10:00:00+00:00", "commit": "c1", "summary": "x"})
    seed_reports(home, [
        {"id": i, "ts": f"2026-10-1{i[1]}T08:00:00+02:00", "routine": who, "run_id": f"{who}:1",
         "title": title, "detail": "", **extra} for i, who, title, extra in (
            ("R1", "self-audit", "clobbered a file", {"target": "radar"}),
            ("R2", "hub", "nobody can drain this", {"target": "deleted"}),
            ("R3", "radar", "fixed", {"target": "self-audit", "answers": "R9", "closes": True}))])
    return c


def test_the_route_serves_the_items_their_counts_and_the_header(client):
    """A report to a routine the daemon does not hold is nobody's work, and one to a routine that runs is
    on its way."""
    data = client.get("/api/items").json()
    assert data["exists"] is True
    assert {i["id"]: i["purpose"] for i in data["items"]} == {
        "F1": "issue", "D1": "issue", "R1": "issue", "R2": "issue", "R3": "exchange"}
    assert data["counts"]["purpose"] == {"issue": 4, "exchange": 1}
    assert data["counts"]["active"] == {
        "worklist": 2, "unread": 0, "folded": 0, "unroutable": 1, "in_transit": 1,
        "by_owner": {"operator": 1, "scheduler-builder": 1}}
    assert data["report"] == {"run_id": "self-audit:20261204-000000", "since": {"commit": "abc"},
                              "generated": "2026-12-04T01:00:00+01:00",
                              "summary": "from the stream"}
    assert [r["commit"] for r in data["changelog"]] == ["c1"]


def test_each_filter_of_the_route_narrows_the_list(client):
    """The counts stay those of everything, or a chip would change its number when another is set."""
    asked = {"type=report": {"R1", "R2", "R3"}, "status=open,in_progress": {"F1", "D1", "R1", "R2"},
             "routine=hub": {"R2"}, "target=radar": {"R1"}, "target=hub": set(),
             "owner=operator": {"D1"}, "purpose=exchange": {"R3"}, "search=clobbered": {"R1"}}
    answers = {query: client.get(f"/api/items?{query}").json() for query in asked}
    assert {q: {i["id"] for i in a["items"]} for q, a in answers.items()} == asked
    assert all(a["counts"]["type"] == {"finding": 1, "decision": 1, "report": 3}
               for a in answers.values())


def test_a_warm_request_does_not_parse_the_changelog_again(client, monkeypatch):
    """Neither for the index nor for the tail the route adds: many tabs ask at once."""
    client.get("/api/items")
    parsed: list[object] = []
    monkeypatch.setattr(changelog, "read", lambda path: parsed.append(path) or [])
    assert client.get("/api/items").json()["changelog"]
    assert parsed == []


def test_an_instance_without_self_audit_still_answers(api_client):
    """There is no ledger, and a summary would be an item too."""
    c, _ = api_client
    assert c.get("/api/items").json() == {
        "exists": False, "routine": "self-audit", "items": [], "total": 0,
        "counts": {"type": {}, "status": {}, "purpose": {},
                   "active": {"worklist": 0, "unread": 0, "folded": 0, "unroutable": 0,
                              "in_transit": 0, "by_owner": {}}}, "report": None,
        "last_run": None, "queued": [], "answered_decisions": []}
