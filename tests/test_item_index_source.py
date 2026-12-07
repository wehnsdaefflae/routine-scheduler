"""F945 step 5: the item index's findings and decisions come from the hook stream, so no reading of this engine opens `audit/report.json` any more — the merge was its last reader, and one surface drawing its halves from a file a routine rewrites whole and a stream that only appends is the divergence the campaign exists to end. The record store's own cutover (step 3) and the report header's (step 4) are pinned in tests/test_hooks_item_read.py; this module is about what the index READS."""

from __future__ import annotations

import json
from pathlib import Path

from rsched import item_records
from rsched.readmodels import items as items_model
from rsched.readmodels import memo


def _home(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "routines"
    (home / "self-audit" / "audit").mkdir(parents=True)
    (home / ".control").mkdir()
    return home, home / "self-audit"


def _report(findings: list[dict], decisions: list[dict] | None = None) -> dict:
    return {"schema": 1, "run_id": "self-audit:20261204-000000",
            "generated": "2026-12-04T01:00:00+01:00", "since": {"commit": "abc"},
            "summary": "", "findings": findings, "decisions": decisions or []}


def test_the_index_serves_the_current_rows_with_the_report_file_gone(tmp_path):
    """The rows of the CURRENT report come from the stream. With no file at all the page still
    has its findings and decisions, with the prose and the fields it shows for each.
    """
    home, rd = _home(tmp_path)
    item_records.observe(home, _report([{"id": "F2", "status": "open", "title": "a finding",
                                         "detail": "d", "severity": "problem"}],
                                       [{"id": "D2", "status": "open", "title": "a decision",
                                         "detail": "d", "options": ["a", "b"]}]))
    assert not (rd / "audit" / "report.json").exists()      # never written in this fixture
    memo.reset()

    served = {i["id"]: i for i in items_model.build(rd, home)["items"]}
    assert served["F2"]["title"] == "a finding"
    assert served["F2"]["severity"] == "problem"
    assert served["D2"]["options"] == ["a", "b"]
    assert served["F2"]["status"] == served["D2"]["status"] == "open"


def test_the_index_never_opens_the_report_file(tmp_path, monkeypatch):
    """The claim where it is falsifiable: building the whole index opens that file zero times.
    Step 4's pin watched the two record reads; this one watches the merge, the last reader left.
    """
    home, rd = _home(tmp_path)
    (rd / "audit" / "report.json").write_text(json.dumps(_report([])), encoding="utf-8")
    item_records.observe(home, _report([{"id": "F4", "status": "open", "title": "t",
                                         "detail": "d"}]))
    opened: list[str] = []
    real = Path.read_text

    def spy(self: Path, *a: object, **k: object) -> str:
        opened.append(str(self))
        return real(self, *a, **k)      # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", spy)
    memo.reset()
    assert "F4" in {i["id"] for i in items_model.build(rd, home)["items"]}
    assert not [p for p in opened if p.endswith("audit/report.json")], opened


def test_a_row_only_the_report_file_holds_is_not_served(tmp_path):
    """The other half of the same claim, which a passing read cannot show: a row written into
    the file with no observation behind it is not an item any surface has.
    """
    home, rd = _home(tmp_path)
    item_records.observe(home, _report([{"id": "F5", "status": "open",
                                         "title": "on the stream", "detail": "d"}]))
    (rd / "audit" / "report.json").write_text(
        json.dumps(_report([{"id": "F5", "status": "open", "title": "on the stream",
                             "detail": "d"},
                            {"id": "F6", "status": "open", "title": "file only",
                             "detail": "d"}])), encoding="utf-8")
    memo.reset()

    assert {i["id"] for i in items_model.build(rd, home)["items"]} == {"F5"}
