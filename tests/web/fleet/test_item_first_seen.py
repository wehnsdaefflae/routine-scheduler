"""How old an item is: the stamp of its first sighting, which the served index carries on every row and
no rewrite of the report moves.
"""

from __future__ import annotations

import json

import pytest

from helpers import seed_report, seed_reports
from rsched.core import memo
from rsched.items import firstseen

REPORT = {
    "schema": 1, "run_id": "self-audit:20260725-000002",
    "generated": "2026-07-25T00:38:00+00:00",
    "since": {"commit": "5854843551", "window": "1 routine run"},
    "summary": "F1 carried; D1 awaits you.",
    "findings": [{"id": "F1", "severity": "problem", "title": "An old finding",
                  "detail": "It has been here a while.", "status": "open"}],
    "decisions": [{"id": "D1", "title": "Pick a path", "detail": "See F1.",
                   "options": ["do it", "leave it"], "status": "open"}],
}

#: One row naming F1, dated long before any stamping began: F1 existed by then.
CHANGELOG = ('{"ts": "2026-07-22T10:00:00+00:00", "commit": "cccc3333", '
             '"run_id": "self-audit:3", "items": ["F1"], '
             '"summary": "0.92.0 \\u2014 F1 was addressed once"}\n')

#: A filed report, whose own time is in the ledger.
BUG_TS = "2026-07-19T21:20:06+02:00"
BUG = {"id": "R1", "ts": BUG_TS, "routine": "routine-improver",
       "run_id": "routine-improver:20260719-190013", "title": "write_file clobbered a file",
       "detail": "append:true overwrote"}


@pytest.fixture
def seeded(api_client):
    """(client, routines home) over a finding, a decision and a filed report."""
    c, tmp = api_client
    home = tmp / "routines"
    audit = home / "self-audit" / "audit"
    audit.mkdir(parents=True)
    seed_report(audit.parent, REPORT)
    (audit / "changelog.jsonl").write_text(CHANGELOG, encoding="utf-8")
    seed_reports(home, [BUG])
    memo.reset()
    return c, home


def _rows(client):
    # without a `status` the index is unfiltered
    return {i["id"]: i for i in client.get("/api/items").json()["items"]}


def test_every_item_row_carries_a_first_seen_stamp(seeded):
    """`origin.ts` is the date of the last rewrite, so without the stamp no age can be told."""
    client, _ = seeded
    rows = _rows(client)
    assert set(rows) >= {"F1", "D1", "R1"}
    for item_id in ("F1", "D1", "R1"):
        assert rows[item_id]["first_seen"], f"{item_id} carries no first_seen stamp"
        assert "first_seen_or_earlier" in rows[item_id]


def test_a_report_keeps_its_real_filing_time_from_the_ledger(seeded):
    """That record is never rewritten, so it is an exact time and no second one is invented."""
    client, _ = seeded
    r1 = _rows(client)["R1"]
    assert r1["first_seen"] == BUG_TS
    assert r1["first_seen_or_earlier"] is False


def test_the_stamp_survives_a_wholesale_rewrite_of_report_json(seeded):
    """Every audit rewrites its report, and the same finding comes back under a new date."""
    client, home = seeded
    before = _rows(client)["F1"]
    rewritten = {**REPORT, "run_id": "self-audit:20261028-140000",
                 "generated": "2026-10-28T14:00:00+00:00"}
    seed_report(home / "self-audit", rewritten)
    after = _rows(client)["F1"]
    assert after["origin"]["ts"] == "2026-10-28T14:00:00+00:00"
    assert after["first_seen"] == before["first_seen"]
    assert after["first_seen_or_earlier"] == before["first_seen_or_earlier"]


def test_an_item_seen_after_stamping_began_reads_as_an_exact_first_sighting(seeded):
    """One already there when stamping began carries a floor instead, never an invented birth
    date; and the two can be put in order."""
    client, home = seeded
    assert _rows(client)["F1"]["first_seen_or_earlier"] is True
    audit = home / "self-audit" / "audit"
    grown = {**REPORT, "findings": [*REPORT["findings"],
                                    {"id": "F900", "severity": "info", "status": "open",
                                     "title": "A finding raised after stamping began",
                                     "detail": ""}]}
    seed_report(audit.parent, grown)
    rows = _rows(client)
    assert rows["F900"]["first_seen_or_earlier"] is False
    assert rows["F900"]["first_seen"] > rows["F1"]["first_seen"]


def test_a_pre_existing_items_floor_uses_its_earliest_changelog_trace(seeded):
    """Without that evidence every item older than the stamping would share one date, and the
    oldest are exactly the ones to tell apart."""
    client, _ = seeded
    f1 = _rows(client)["F1"]
    assert f1["first_seen"] == "2026-07-22T10:00:00+00:00"
    assert f1["first_seen_or_earlier"] is True


def test_the_stamp_is_served_fresh_rather_than_from_the_memoized_index(seeded):
    """The store is written while the index is served, so it is no input of the memo: a warm
    answer with the store gone stamps anew instead of serving rows without a date."""
    client, home = seeded
    assert _rows(client)["F1"]["first_seen"]
    store = home / ".control" / "item-first-seen.json"
    assert store.is_file()
    store.unlink()
    assert _rows(client)["F1"]["first_seen"]


def test_a_stamp_is_never_moved_by_a_later_pass(tmp_path):
    """Every request stamps, so a store that stamped again would read "today" forever."""
    home = tmp_path / "routines"
    firstseen.stamp(home, ["F1"])
    first = firstseen.read_first_seen(home)["items"]["F1"]
    firstseen.stamp(home, ["F1", "F2"])
    store = firstseen.read_first_seen(home)
    assert store["items"]["F1"] == first
    assert store["items"]["F2"]
    assert store["epoch"] == first


def test_only_item_ids_reach_the_store(tmp_path):
    """The serve path passes the whole index, where a run summary carries its run's id."""
    home = tmp_path / "routines"
    firstseen.stamp(home, ["F1", "X99", "", "self-audit:20261028-140001", "d7", "r10000"])
    assert set(firstseen.read_first_seen(home)["items"]) == {"F1", "D7", "R10000"}


def test_a_malformed_store_on_disk_reads_as_empty_rather_than_crashing(tmp_path):
    """Junk in it may not take the page down, and a key that is no item id is not read back."""
    home = tmp_path / "routines"
    control = home / ".control"
    control.mkdir(parents=True)
    (control / "item-first-seen.json").write_text("not json at all", encoding="utf-8")
    assert firstseen.read_first_seen(home) == {"epoch": "", "items": {}, "backfilled": set()}
    (control / "item-first-seen.json").write_text(
        json.dumps({"epoch": "2026-10-28T14:00:00+02:00",
                    "items": {"F1": "2026-10-28T14:00:00+02:00", "nonsense": "x",
                              "D2": 17}}), encoding="utf-8")
    store = firstseen.read_first_seen(home)
    assert set(store["items"]) == {"F1"}


def test_an_unstamped_row_with_no_trace_reads_as_a_floor_not_as_new(tmp_path):
    """"Today" would be a claim the store cannot make about an item it never saw."""
    home = tmp_path / "routines"
    firstseen.stamp(home, ["F1"])
    store = firstseen.read_first_seen(home)
    stamp, floor = firstseen.row_stamp({"id": "F404", "origin": {"ts": ""}}, store)
    assert stamp == store["epoch"] and floor is True
