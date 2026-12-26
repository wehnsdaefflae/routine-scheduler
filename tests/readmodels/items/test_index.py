"""The maintenance index is derived: findings and decisions from the item records, reports from their ledger,
the changelog and the operator's answers beside them, and nothing that was written for the
page. Read again after any change it is what a rebuild from nothing is."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from helpers import hook_of_row, seed_report, seed_reports
from item_home import item_home, report, row, served, write_changelog
from rsched.core import memo
from rsched.core.paths import atomic_write_json, read_jsonl
from rsched.hooks import store as hookstore
from rsched.items import records
from rsched.items.records import SELF_AUDIT_SLUG
from rsched.messages.reports.ledger import fold_rows
from rsched.readmodels.items import index


@pytest.fixture
def home(tmp_path) -> Path:
    return item_home(tmp_path)


def _filed(report_id: str, ts: str = "2026-07-26T00:00:00+00:00", **fields) -> dict:
    return {"id": report_id, "ts": ts, "routine": "alpha", "run_id": "alpha:1",
            "title": f"about {report_id}", "detail": "", **fields}


def _answer(home: Path, **markers: str) -> None:
    atomic_write_json(home / SELF_AUDIT_SLUG / "audit" / "decisions-answered.json", markers)


def test_the_index_after_each_change_is_the_one_a_rebuild_gives(home):
    """A source the kept answer did not watch would leave the two apart from that change on. Every
    kind of source moves once here, the projections last."""
    audit = home / SELF_AUDIT_SLUG
    changes = [
        lambda: seed_report(audit, report(row("F1"), decisions=(row("D1", options=["a", "b"]),))),
        lambda: seed_reports(home, [_filed("R1", target="beta")]),
        lambda: hookstore.write(home, hook_of_row(_filed("R2", answers="R1", closes=True))),
        lambda: write_changelog(home, {"ts": "2026-12-05T00:00:00+00:00", "items": ["F1", "F9"]}),
        lambda: _answer(home, D1="2026-12-05T09:00:00+00:00"),
        lambda: atomic_write_json(audit / "inbox" / "msg-audit-decision-a.json",
                                  {"text": "[AUDIT decision · D1] selected: a", "kind": "decision",
                                   "target": "D1", "choice": "a", "via": "web-audit",
                                   "ts": "2026-12-05T09:00:00+00:00"}),
        lambda: records.observe(home, report(row("F2", "in_progress")))]
    seen = [index.build(audit, home)]
    for change in changes:
        change()
        seen.append(index.build(audit, home))
        assert seen[-1] == index._build(audit, home)
        assert seen[-1] != seen[-2]
    assert set(served(home)) == {"F1", "F2", "F9", "D1", "R1", "R2"}


def test_an_unchanged_ledger_is_not_read_again(home, monkeypatch):
    """The page asks on every event of the console; what it does to its rows stays its own."""
    seed_report(home / SELF_AUDIT_SLUG, report(row("F1")))
    builds: list[Path] = []
    real = index._build
    monkeypatch.setattr(index, "_build", lambda *a: builds.append(a[1]) or real(*a))
    served(home)["F1"]["title"] = "scribbled on"
    assert served(home)["F1"]["title"] == "about F1"
    assert builds == [home]


def test_an_empty_home_has_an_empty_index(tmp_path):
    """Not one source exists."""
    assert index.build(tmp_path / SELF_AUDIT_SLUG, tmp_path)["items"] == []


def test_the_report_file_is_neither_opened_nor_served(home, monkeypatch):
    """A row only the file holds is no item: a routine rewrites it whole, and may be in the middle."""
    records.observe(home, report(row("F5")))
    (home / SELF_AUDIT_SLUG / "audit" / "report.json").write_text(
        json.dumps(report(row("F5"), row("F6"))), encoding="utf-8")
    opened: list[str] = []
    real = Path.read_text
    monkeypatch.setattr(Path, "read_text",
                        lambda self, *a, **k: opened.append(self.name) or real(self, *a, **k))
    memo.reset()
    assert list(served(home)) == ["F5"]
    assert "report.json" not in opened


@pytest.mark.parametrize(("entry", "status"), [
    ({"status": "open"}, "open"), ({"status": " Settled "}, "settled"),
    ({"status": "FIXED-ish"}, "unknown"), ({}, "unknown")])
def test_a_status_is_the_recorded_one_or_unknown(home, entry, status):
    """Never read out of the title or the prose, and no synonym is translated."""
    records.observe(home, report({"id": "F1", "title": "fixed and shipped", "detail": "done",
                                  **entry}))
    assert served(home)["F1"]["status"] == status


def test_an_answer_settles_a_decision_whose_row_says_nothing(home):
    """A recorded status wins over it, since the work an answer authorized may still be owed."""
    said = {"id": "D3", "title": "t", "detail": ""}
    records.observe(home, report(decisions=(said, row("D1", options=["a", "b"]))))
    _answer(home, D3="2026-12-05T09:00:00+00:00", D1="2026-12-05T09:00:00+00:00")
    got = served(home)
    assert (got["D3"]["status"], got["D1"]["status"]) == ("settled", "open")


def test_an_item_no_record_holds_lives_through_the_changelog_alone(home):
    """Addressed, with nothing invented for its title, and dated by the first row that names it."""
    write_changelog(home, *({"ts": f"2026-07-2{n}T10:00:00+00:00", "commit": f"c{n}",
                             "summary": "F9 and D9"} for n in (0, 1)))
    got = served(home)
    f9 = got["F9"]
    assert (f9["archive_only"], f9["status"], f9["title"], f9["detail"]) == (
        True, "addressed", "", "")
    assert (f9["type"], got["D9"]["type"]) == ("finding", "decision")
    assert f9["origin"]["commit"] == "c0"


def test_a_report_is_addressed_by_a_row_that_names_it_and_open_until_then(home):
    """It was filed, which is a status, where a finding without one is unknown."""
    seed_reports(home, [_filed("R1"), _filed("R2")])
    write_changelog(home, {"ts": "2026-07-28T10:00:00+00:00", "commit": "c", "items": ["R2"]},
                    {"ts": "2026-07-28T11:00:00+00:00", "commit": "d", "summary": "R1 mentioned"})
    got = served(home)
    assert (got["R1"]["status"], got["R1"]["addressed"]) == ("open", [])
    assert (got["R2"]["status"], got["R2"]["addressed"][0]["commit"]) == ("addressed", "c")


def test_an_item_says_what_it_is_and_where_it_came_from(home):
    """With the other items its prose names, whatever the length of their numbers."""
    records.observe(home, report(
        row("F1", severity="problem", detail="Blocked on D1.", evidence=["loop.py"]),
        decisions=(row("D1", options=["do it", "leave it"]),
                   row("D2", "settled", resolution="did it"))))
    seed_reports(home, [_filed("R12345", detail="follows up R10001 and F12345")])
    got = served(home)
    f1 = got["F1"]
    assert (f1["type"], f1["severity"], f1["evidence"], f1["refs"]) == (
        "finding", "problem", ["loop.py"], ["D1"])
    assert f1["origin"] == {"routine": "self-audit", "run_id": "self-audit:20261204-000000",
                            "ts": "2026-12-04T01:00:00+01:00", "commit": "abc"}
    assert (got["D1"]["options"], got["D2"]["resolution"]) == (["do it", "leave it"], "did it")
    r = got["R12345"]
    assert (r["type"], r["refs"]) == ("report", ["F12345", "R10001"])
    assert (r["origin"]["routine"], r["origin"]["run_id"]) == ("alpha", "alpha:1")


def test_the_index_is_newest_first_by_instant(home):
    """Across the end of summer time the stamps' text sorts the other way round; within one moment the
    higher number leads."""
    seed_reports(home, [_filed("R7", "2026-10-25T02:10:00+01:00"),
                        _filed("R8", "2026-10-25T02:30:00+02:00"),
                        _filed("R10", "2026-10-25T02:30:00+02:00"),
                        _filed("R6", "2026-10-26T00:00:00+01:00")])
    assert list(served(home)) == ["R6", "R7", "R10", "R8"]


def test_a_withdrawn_reply_settles_nothing(home):
    """What it answered is open again; the first reply that stands is the one that closed a row."""
    seed_reports(home, [
        _filed("R1"), _filed("R2"), _filed("R3", settles=["R1", "R2"]),
        _filed("R4", settles=["R2"]), _filed("R5", settles=["R2"]),
        {"id": "R3", "event": "retracted", "ts": "2026-08-05T10:00:00+02:00", "run_id": "alpha:2"}])
    got = served(home)
    assert (got["R1"]["status"], got["R1"]["answered_by"]) == ("open", "")
    assert (got["R2"]["status"], got["R2"]["answered_by"]) == ("settled", "R4")


def test_a_report_taken_over_belongs_to_whom_its_carrier_went_to(home):
    """Read as addressed to nobody, it would be routed a second time."""
    seed_reports(home, [
        _filed("R1"), _filed("R3", target="global-utils-review", supersedes=["R1"]),
        {"id": "R1", "event": "superseded", "ts": "2026-08-05T10:00:00+02:00", "by": "R3",
         "to": "global-utils-review"}])
    assert served(home)["R1"]["to"] == "global-utils-review"


def test_a_fold_stamp_of_another_shape_is_no_fold(home, monkeypatch):
    """A ledger trimmed by hand can hold one, and one such row would fail the whole page. The row is its
    own thread, and what was folded into it reads its status. The stream cannot carry it, so the
    rows are given to the index as the file has them."""
    monkeypatch.setattr(index, "read_reports", lambda path: fold_rows(read_jsonl(path)))
    (home / ".control" / "reports.jsonl").write_text("".join(json.dumps(r) + "\n" for r in (
        _filed("R3", target="owner", superseded="R1"), _filed("R4", settles=["R3"]), _filed("R5"),
        {"event": "superseded", "id": "R5", "by": "R3", "to": "owner",
         "ts": "2026-07-26T03:00:00+00:00"})), encoding="utf-8")
    got = served(home)
    assert (got["R3"]["superseded"], got["R3"]["status"]) == ({}, "settled")
    assert got["R5"]["status"] == "settled"
