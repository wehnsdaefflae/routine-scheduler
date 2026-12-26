"""The records, the report's header and the current report are read from the hook stream alone: never from
the record file and never from the report a routine may be rewriting."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from item_home import item_home, report, row
from rsched.core import memo
from rsched.hooks import store as hookstore
from rsched.items import records
from rsched.items.records import SELF_AUDIT_SLUG, entry_hook


@pytest.fixture
def home(tmp_path) -> Path:
    return item_home(tmp_path)


def test_a_record_only_the_file_holds_is_not_served(home):
    """And one only the stream holds is."""
    records.observe(home, report(row("F3")))
    records.records_path(home).write_text(json.dumps({"F1": {"kind": "finding"}}),
                                          encoding="utf-8")
    memo.reset()
    assert list(records.read_records(home)) == ["F3"]


def test_an_observation_is_seen_by_the_very_next_read(home):
    """The kept fold is vouched for by the stream, which is written first."""
    records.observe(home, report(row("F1")))
    assert list(records.read_records(home)) == ["F1"]
    records.observe(home, report(row("F1"), row("F2")))
    assert list(records.read_records(home)) == ["F1", "F2"]


def test_the_header_is_the_newest_observations(home):
    """With all four of its fields. The older record was written last here, so its place in the fold is
    not what decides."""
    assert records.read_header(home) is None      # none yet, which is not an empty one
    for when, name, rows in (("2026-12-01T01:00:00+01:00", "older", [row("F2")]),
                             ("2026-12-05T01:00:00+01:00", "newer", [row("F1")])):
        records.observe(home, report(*rows, run_id=f"self-audit:{name}", summary=name), at=when)
    assert records.read_header(home) == {
        "run_id": "self-audit:newer", "generated": "2026-12-04T01:00:00+01:00",
        "since": {"commit": "abc"}, "summary": "newer"}


def test_a_header_of_another_shape_still_reaches_the_page_whole(home):
    """The page looks into `since` as an object. A row this engine's writer did not make may hold
    anything, and the stream keeps it for good."""
    hookstore.write(home, entry_hook(
        item_id="F1", kind="finding", entry=row("F1"),
        report={"run_id": "self-audit:1", "generated": "g", "since": "by hand", "summary": "s"},
        ts="2026-12-05T01:00:00+01:00"))
    assert records.read_header(home) == {"run_id": "self-audit:1", "generated": "g",
                                         "since": {}, "summary": "s"}


def test_the_current_report_holds_what_the_newest_one_did(home):
    """Every row ever carried is kept, so one without its departure read would come back as current."""
    decisions = (row("D7", options=["a", "b"]), row("D8", options=["a", "b"]))
    records.observe(home, report(row("F1"), decisions=decisions))
    records.observe(home, report(decisions=decisions[:1]))
    current = records.read_report(home)
    assert (current["findings"], current["decisions"]) == ([], [decisions[0]])
    assert current["run_id"] == "self-audit:20261204-000000"


def test_no_read_opens_the_report_or_the_record_file(home, monkeypatch):
    """A read that did would look right for as long as they agreed with the stream."""
    records.observe(home, report(row("F8")))
    (home / SELF_AUDIT_SLUG / "audit" / "report.json").write_text("{}", encoding="utf-8")
    opened: list[str] = []
    real = Path.read_text
    monkeypatch.setattr(Path, "read_text",
                        lambda self, *a, **k: opened.append(self.name) or real(self, *a, **k))
    memo.reset()
    assert list(records.read_records(home)) == ["F8"]
    assert records.read_header(home)
    assert records.read_report(home)["findings"]
    assert not {"report.json", "item-records.json"} & set(opened)
