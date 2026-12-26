"""A row self-audit's rewrite left out stays an item with its last recorded status: only that status, or a
release that names it afterwards, ends it."""

from __future__ import annotations

from item_home import item_home, report, row, served, write_changelog
from rsched.items import records

LEFT = "2026-11-02T00:00:00+00:00"


def _departed(tmp_path, *rows: dict):
    """A home whose report held `rows` and then, at `LEFT`, one other."""
    home = item_home(tmp_path)
    records.observe(home, report(*rows), at="2026-11-01T00:00:00+00:00")
    records.observe(home, report(row("F900")), at=LEFT)
    return home


def test_a_row_dropped_while_live_is_still_live(tmp_path):
    """With its prose and its owner, and marked as gone from the report; a settled one stays settled."""
    home = _departed(tmp_path, row("F216", owner="scheduler-builder"), row("F217", "settled"))
    got = served(home)
    item = got["F216"]
    assert (item["status"], item["title"], item["owner"]) == (
        "open", "about F216", "scheduler-builder")
    assert (item["left_report"], item["archive_only"]) == (LEFT, False)
    assert got["F217"]["status"] == "settled"


def test_a_release_after_it_left_addresses_it_and_one_before_does_not(tmp_path):
    """An earlier one is already in its status. A stamp that names no zone is the host's local time, as
    everywhere: left unread, the row would stay live for good."""
    home = _departed(tmp_path, *(row(i, "in_progress") for i in ("F1", "F2", "F3")))
    write_changelog(home, {"ts": "2026-11-03T00:00:00+00:00", "items": ["F1"]},
                    {"ts": "2026-10-30T00:00:00+00:00", "items": ["F2"]},
                    {"ts": "2026-11-05T00:00:00", "items": ["F3"]})
    got = served(home)
    assert [got[i]["status"] for i in ("F1", "F2", "F3")] == [
        "addressed", "in_progress", "addressed"]


def test_a_departed_row_without_a_status_is_addressed_by_any_release(tmp_path):
    """Whenever that was; and unknown without one."""
    home = _departed(tmp_path, *({"id": i, "title": "old"} for i in ("F125", "F126")))
    write_changelog(home, {"ts": "2026-07-20T00:00:00+00:00", "items": ["F125"]})
    got = served(home)
    assert (got["F125"]["status"], got["F126"]["status"]) == ("addressed", "unknown")
