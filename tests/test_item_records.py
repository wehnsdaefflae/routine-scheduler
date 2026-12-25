"""No finding or decision self-audit's report.json ever carried can vanish (rsched/items/records.py)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from rsched.daemon.watches.item_records import ItemRecordWatch
from rsched.items import records
from rsched.readmodels.items import index


def _home(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "routines"
    audit = home / "self-audit" / "audit"
    audit.mkdir(parents=True)
    (home / ".control").mkdir()
    return home, home / "self-audit"


def _report(routine_dir: Path, findings: list[dict], decisions: list[dict] | None = None,
            run: str = "self-audit:20261105-003000") -> dict:
    report = {"schema": 1, "run_id": run, "generated": "2026-11-05T01:00:00+01:00",
              "since": {"commit": "abc"}, "summary": "", "findings": findings,
              "decisions": decisions or []}
    (routine_dir / "audit" / "report.json").write_text(json.dumps(report))
    return report


def _items(routine_dir: Path, home: Path) -> dict[str, dict]:
    return {i["id"]: i for i in index._build(routine_dir, home)["items"]}


def test_a_row_dropped_while_live_stays_live_in_the_index(tmp_path):
    home, rd = _home(tmp_path)
    records.observe(home, _report(rd, [
        {"id": "F216", "status": "open", "owner": "scheduler-builder",
         "title": "multiline run input", "detail": "the run page's message field…"},
        {"id": "F217", "status": "settled", "title": "copy buttons", "detail": "done"}]))
    dropped = records.observe(home, _report(rd, [
        {"id": "F900", "status": "open", "title": "a new one", "detail": ""}]))
    assert dropped == ["F216"], "only the LIVE departure is a loss"
    got = _items(rd, home)
    assert got["F216"]["status"] == "open"
    assert got["F216"]["title"] == "multiline run input", "the prose survives with it"
    assert got["F216"]["owner"] == "scheduler-builder"
    assert got["F216"]["left_report"] and not got["F216"]["archive_only"]
    assert got["F217"]["status"] == "settled"


def test_a_release_after_it_left_addresses_it_and_one_before_does_not(tmp_path):
    home, rd = _home(tmp_path)
    records.observe(home, _report(rd, [{"id": "F1", "status": "in_progress"},
                                       {"id": "F2", "status": "in_progress"}]),
                    at="2026-11-01T00:00:00+00:00")
    records.observe(home, _report(rd, [{"id": "F3", "status": "open"}]),
                    at="2026-11-02T00:00:00+00:00")
    rows = [{"ts": "2026-11-03T00:00:00+00:00", "commit": "c1", "summary": "x",
             "items": ["F1"]},
            {"ts": "2026-10-30T00:00:00+00:00", "commit": "c0", "summary": "y",
             "items": ["F2"]}]
    (rd / "audit" / "changelog.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    got = _items(rd, home)
    assert got["F1"]["status"] == "addressed"
    assert got["F2"]["status"] == "in_progress", "a release from before it left is in its status"


def test_an_empty_or_rowless_report_records_no_departures(tmp_path):
    home, rd = _home(tmp_path)
    records.observe(home, _report(rd, [{"id": "F1", "status": "open"}]))
    assert records.observe(home, _report(rd, [])) == []
    assert records.read_file_records(home)["F1"]["left"] == ""


def test_a_row_that_returns_clears_its_departure(tmp_path):
    home, rd = _home(tmp_path)
    records.observe(home, _report(rd, [{"id": "D7", "status": "open"}]))
    records.observe(home, _report(rd, [{"id": "D8", "status": "open"}]))
    records.observe(home, _report(rd, [], [{"id": "D7", "status": "settled",
                                            "options": ["a", "b"]}]))
    rec = records.read_file_records(home)["D7"]
    assert rec["left"] == "" and rec["kind"] == "decision"
    assert rec["entry"]["status"] == "settled"


def test_the_watch_observes_on_change_and_files_the_live_loss(tmp_path, monkeypatch):
    home, rd = _home(tmp_path)
    filed: list[tuple[str, dict]] = []
    monkeypatch.setattr("rsched.daemon.watches.item_records.log_health_event",
                        lambda _h, event, **kw: filed.append((event, kw)))
    watch = ItemRecordWatch(SimpleNamespace(routines_home=home))
    assert watch.check() == [], "no report yet: nothing to observe"
    _report(rd, [{"id": "F445", "status": "in_progress"}])
    assert watch.check() == []
    assert watch.check() == [], "unchanged stat: not read again"
    _report(rd, [{"id": "F447", "status": "open"}, {"id": "F448", "status": "open"}])
    assert watch.check() == ["F445"]
    assert filed and filed[0][0] == "item_dropped_live"
    assert filed[0][1]["items"] == "F445"


def test_the_records_store_invalidates_the_index_memo(tmp_path):
    home, rd = _home(tmp_path)
    assert records.records_path(home) in index.source_paths(rd, home)


def test_a_record_with_no_status_falls_back_to_the_changelog(tmp_path):
    """July rows carried no `status`; before the records existed such a row was `addressed` by
    its changelog row, and the record must not demote it to `unknown`."""
    home, rd = _home(tmp_path)
    records.observe(home, _report(rd, [{"id": "F125", "title": "old"},
                                       {"id": "F126", "title": "older"}]))
    records.observe(home, _report(rd, [{"id": "F900", "status": "open"}]))
    row = {"ts": "2026-07-20T00:00:00+00:00", "commit": "c", "summary": "s", "items": ["F125"]}
    (rd / "audit" / "changelog.jsonl").write_text(json.dumps(row))
    got = _items(rd, home)
    assert got["F125"]["status"] == "addressed"
    assert got["F126"]["status"] == "unknown", "no status and no changelog row: honestly unknown"


def test_a_release_whose_stamp_names_no_zone_still_addresses_a_row_it_shipped_after(tmp_path):
    """A stamp with no offset is the host's local time, as every other reader takes it; ignored,
    the row would stay live for good although a later release names it."""
    home, rd = _home(tmp_path)
    records.observe(home, _report(rd, [{"id": "F1", "status": "in_progress"}]),
                    at="2026-11-01T00:00:00+00:00")
    records.observe(home, _report(rd, [{"id": "F3", "status": "open"}]),
                    at="2026-11-02T00:00:00+00:00")
    row = {"ts": "2026-11-05T00:00:00", "commit": "c1", "summary": "x", "items": ["F1"]}
    (rd / "audit" / "changelog.jsonl").write_text(json.dumps(row))
    assert _items(rd, home)["F1"]["status"] == "addressed"
