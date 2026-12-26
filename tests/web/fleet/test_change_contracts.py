"""`GET /api/changes/{slug}` serves the change contracts a routine declared, beside the general
reading of the same changes. Writing and scoring them is tested with `measures/changes`.
"""

from __future__ import annotations

from helpers import measured_run, write_usage_stream
from rsched.core.paths import append_jsonl
from rsched.measures.changes import contract_record


def test_a_routines_contracts_are_served_beside_its_changes(api_client, make_routine):
    """A verdict on what a change aimed at is only readable beside what it did overall."""
    client, _ = api_client
    d = make_routine(slug="builder")
    write_usage_stream(d.parent, [measured_run(n, slug="builder") for n in (1, 2)])
    append_jsonl(contract_record.contract_path(d), {
        "ts": "2026-10-01T12:00:00+00:00", "change": "feed", "component": "rsched",
        "targets": ["friction:edit_miss"], "direction": "down", "runs": 2, "rollback": "dec0de"})
    body = client.get("/api/changes/builder").json()
    assert [row["change"] for row in body["contracts"]["contracts"]] == ["feed"]
    assert "changes" in body


def test_a_routine_that_declared_none_says_so(api_client, make_routine):
    """An absent key would read as a build that does not serve them."""
    client, _ = api_client
    make_routine(slug="quiet")
    contracts = client.get("/api/changes/quiet").json()["contracts"]
    assert (contracts["contracts"], contracts["malformed"]) == ([], 0)
