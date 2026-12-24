"""F945 step 5: the item index's findings and decisions come from the hook stream, so no reading of this engine opens `audit/report.json` any more — the merge was its last reader, and one surface drawing its halves from a file a routine rewrites whole and a stream that only appends is the divergence the campaign exists to end. The record store's own cutover (step 3) and the report header's (step 4) are pinned in tests/test_hooks_item_read.py; this module is about what the index READS."""

from __future__ import annotations

import json
from pathlib import Path

from rsched.core import memo
from rsched.items import item_records
from rsched.readmodels.items import items as items_model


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


def test_the_deferral_orphans_come_from_the_stream_with_the_file_gone(tmp_path):
    """The LAST TWO readers, 1 of 2: the deferral-orphan banner. Its findings came off the file
    while the rows it banners above came from the stream, so a banner could name a carrier the
    list below it did not show — and a banner built from a half-written rewrite describes work
    that never left the ledger.
    """
    from rsched.readmodels.items import orphans

    home, rd = _home(tmp_path)
    # The shape `find` looks for: a row that DEFERS to a carrier, and a carrier that CLOSED
    # without its closure naming the deferred row.
    item_records.observe(home, _report(
        [{"id": "F324", "status": "addressed", "title": "the panel",
          "detail": "the live rendering is deferred to F900"},
         {"id": "F900", "status": "addressed", "title": "the carrier",
          "detail": "the shared component ships here"}]))
    (rd / "audit" / "changelog.jsonl").write_text("", encoding="utf-8")
    assert not (rd / "audit" / "report.json").exists()      # never written in this fixture
    memo.reset()
    assert [o["carrier"] for o in orphans.load(rd)] == ["F900"]


def test_the_decisions_ledger_comes_from_the_stream_with_the_file_gone(tmp_path):
    """The LAST TWO readers, 2 of 2: the answerable cards on the Decisions page. These are the
    rows the operator is ASKED about, so they must be the rows the index lists — reading them
    off a file a routine rewrites whole is how he comes to be asked a decision no surface shows.
    """
    from rsched.readmodels.decisions.decisions_ledger import _audit_decisions_fresh

    home, rd = _home(tmp_path)
    (rd / "inbox").mkdir(exist_ok=True)
    item_records.observe(home, _report([], [{"id": "D7", "title": "Pick a path",
                                             "detail": "context", "status": "open",
                                             "options": ["A", "B"]}]))
    assert not (rd / "audit" / "report.json").exists()
    memo.reset()
    assert [d["qid"] for d in _audit_decisions_fresh(rd)] == ["audit:D7"]


def test_a_row_that_left_the_report_reaches_neither_new_reader(tmp_path):
    """`read_report` means the CURRENT report, so a row a later observation dropped is gone from
    it. Without this the stream's whole point inverts: the records store keeps every row ever
    carried, so a reader that ignored the `left` stamp would offer the operator decision cards
    self-audit retired months ago — the opposite failure to the one the cutover fixes.
    """
    from rsched.readmodels.decisions.decisions_ledger import _audit_decisions_fresh

    home, rd = _home(tmp_path)
    (rd / "inbox").mkdir(exist_ok=True)
    both = [{"id": "D7", "title": "still open", "detail": "c", "status": "open",
             "options": ["A", "B"]},
            {"id": "D8", "title": "retired", "detail": "c", "status": "open",
             "options": ["A", "B"]}]
    item_records.observe(home, _report([], both))
    item_records.observe(home, _report([], both[:1]))   # the next report omits D8
    memo.reset()
    assert [d["qid"] for d in _audit_decisions_fresh(rd)] == ["audit:D7"]


def test_neither_of_the_last_two_readers_opens_the_report_file(tmp_path, monkeypatch):
    """The cutover's own pin. A reading that still opened the file would keep working for as
    long as the file agreed with the stream, which is exactly how this divergence went unseen.
    """
    from rsched.readmodels.decisions.decisions_ledger import _audit_decisions_fresh
    from rsched.readmodels.items import orphans

    home, rd = _home(tmp_path)
    (rd / "inbox").mkdir(exist_ok=True)
    # A file holding a DIFFERENT row set: if either reader opened it, the row below appears.
    (rd / "audit" / "report.json").write_text(
        json.dumps(_report([{"id": "F99", "status": "addressed", "title": "file only",
                             "detail": "deferred the rest to F900"}],
                           [{"id": "D99", "title": "file only", "detail": "c",
                             "status": "open", "options": ["A", "B"]}])), encoding="utf-8")
    item_records.observe(home, _report([], [{"id": "D7", "title": "on the stream",
                                             "detail": "c", "status": "open",
                                             "options": ["A", "B"]}]))
    (rd / "audit" / "changelog.jsonl").write_text(
        json.dumps({"ts": "t", "commit": "c", "items": ["F99"],
                    "summary": "deferred to F900"}) + "\n", encoding="utf-8")
    opened: list[str] = []
    real = Path.read_text

    def spy(self, *a, **kw):
        opened.append(str(self))
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", spy)
    memo.reset()
    assert [d["qid"] for d in _audit_decisions_fresh(rd)] == ["audit:D7"]
    assert orphans.load(rd) == []        # F99 is the FILE's row, so no orphan is banner-ed
    assert not [p for p in opened if p.endswith("audit/report.json")], opened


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
