"""F945 step 3: every item surface READS the hook stream, and `item-records.json` is its
projection — written for readers outside the engine, never read by it except by the backfill.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rsched.core import memo
from rsched.hooks import store as hookstore
from rsched.items import item_records
from rsched.items.itemproj import SOURCE, entry_hook, rebuild
from rsched.readmodels.items import items as items_model

LIVE = Path("/home/mark/routines")

#: A pre-stream record, in the store's own shape — what the backfill has to carry over.
OLD: dict[str, dict] = {
    "F1": {"kind": "finding",
           "entry": {"id": "F1", "status": "open", "title": "from before the stream",
                     "detail": "d", "severity": "problem", "owner": "self-audit"},
           "report": {"run_id": "self-audit:1", "generated": "g", "since": {}},
           "seen": "2026-11-01T01:00:00+01:00", "left": ""},
}


def _home(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "routines"
    (home / "self-audit" / "audit").mkdir(parents=True)
    (home / ".control").mkdir()
    return home, home / "self-audit"


def _report(findings: list[dict], decisions: list[dict] | None = None) -> dict:
    return {"schema": 1, "run_id": "self-audit:20261204-000000",
            "generated": "2026-12-04T01:00:00+01:00", "since": {"commit": "abc"},
            "summary": "", "findings": findings, "decisions": decisions or []}


def _observe(home: Path, *findings: dict) -> None:
    item_records.observe(home, _report(list(findings)))


@pytest.mark.skipif(not (LIVE / ".control" / "item-records.json").is_file(),
                    reason="no live stores on this host")
def test_the_live_stream_folds_to_the_live_record_file():
    """Over the real stores: the fold of the stream IS the file, id for id and record for
    record. The cutover's premise, measured where it has to hold.
    """
    memo.reset()
    assert item_records.read_records(LIVE) == item_records.read_file_records(LIVE)


def test_a_record_only_the_file_has_is_not_served(tmp_path):
    """The stream is the ONLY read source: a record hand-written into `item-records.json` with
    no hook behind it is not an item any surface shows.
    """
    home, _rd = _home(tmp_path)
    item_records.records_path(home).write_text(json.dumps(OLD), encoding="utf-8")
    assert item_records.read_records(home) == {}
    assert item_records.read_file_records(home) == OLD, "the file itself is untouched"


def test_the_read_never_opens_the_record_file(tmp_path, monkeypatch):
    """A cache miss folds the stream alone. `read_json` opens through `Path.read_text`, which
    is what the spy watches.
    """
    home, _rd = _home(tmp_path)
    _observe(home, {"id": "F7", "status": "open", "title": "t", "detail": "d"})
    opened: list[str] = []
    real = Path.read_text

    def spy(self: Path, *a: object, **k: object) -> str:
        opened.append(self.name)
        return real(self, *a, **k)      # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", spy)
    memo.reset()
    assert sorted(item_records.read_records(home)) == ["F7"]
    assert item_records.records_path(home).name not in opened, opened


def test_an_observation_is_visible_to_the_very_next_read(tmp_path):
    """The memoized read must not serve a fold from before the newest observation — the
    regression a fingerprint over the projection alone would risk, since the hook is first.
    """
    home, _rd = _home(tmp_path)
    _observe(home, {"id": "F1", "status": "open", "title": "t", "detail": "d"})
    assert sorted(item_records.read_records(home)) == ["F1"]
    _observe(home, {"id": "F1", "status": "open", "title": "t", "detail": "d"},
             {"id": "F2", "status": "open", "title": "t", "detail": "d"})
    assert sorted(item_records.read_records(home)) == ["F1", "F2"]


def test_the_served_read_comes_from_the_stream_not_the_file(tmp_path):
    """The claim of step 3, made falsifiable: a record the STREAM has and the projection does
    not IS served.
    """
    home, _rd = _home(tmp_path)
    _observe(home, {"id": "F3", "status": "open", "title": "t", "detail": "d"})
    item_records.records_path(home).unlink()
    memo.reset()
    assert sorted(item_records.read_records(home)) == ["F3"], "the stream's own record"
    assert item_records.read_file_records(home) == {}


def test_the_backfill_still_reads_the_file_the_stream_does_not_know(tmp_path):
    """The trap this step creates and the reason one read stays on the file. The seed decides
    to carry the pre-stream history by finding no item row on the stream — so a seed reading
    through the cutover would fold the stream, find it empty, and seed from nothing, losing
    every row the store collected before the stream carried any (1,313 on the live instance).
    """
    home, _rd = _home(tmp_path)
    item_records.records_path(home).write_text(json.dumps(OLD), encoding="utf-8")
    assert not [h for h in hookstore.read_hooks(home) if h.source == SOURCE]

    _observe(home, {"id": "F9", "status": "open", "title": "new", "detail": "d"})

    assert sorted(item_records.read_records(home)) == ["F1", "F9"], "the history carried over"
    carried = item_records.read_records(home)["F1"]
    assert carried["entry"] == OLD["F1"]["entry"], "the row itself, verbatim"
    assert carried["kind"] == OLD["F1"]["kind"]
    # And correctly departed: the observing report holds F9 alone, so F1 left it. That is the
    # `observed` row doing its job on a seeded record, not the backfill losing anything.
    assert carried["left"], "a seeded row the new report omits is stamped as departed"


def test_the_item_index_builds_from_the_stream(tmp_path):
    """End to end, which is what F945 is for: the index serves an item whose only source is a
    hook row. Its memo fingerprint must cover the stream for this to be true twice.
    """
    home, rd = _home(tmp_path)
    (rd / "audit" / "report.json").write_text(json.dumps(_report([])), encoding="utf-8")
    _observe(home, {"id": "F5", "status": "open", "title": "stream only", "detail": "d"})
    item_records.records_path(home).unlink()
    memo.reset()

    served = {i["id"]: i for i in items_model.build(rd, home)["items"]}
    assert served["F5"]["title"] == "stream only"
    assert served["F5"]["status"] == "open"

    _observe(home, {"id": "F5", "status": "open", "title": "stream only", "detail": "d"},
             {"id": "F6", "status": "open", "title": "also", "detail": "d"})
    after = {i["id"] for i in items_model.build(rd, home)["items"]}
    assert after == {"F5", "F6"}, "the index memo follows the stream"


def test_the_index_memo_vouches_for_the_stream_it_reads(tmp_path):
    """The fingerprint names every file a reading opens. Two of the index's sources are read
    from the stream now (reports since D152 step 9, records since this step), so the stream
    belongs in it — without it an append whose projection write failed would keep serving the
    pre-append index.
    """
    home, rd = _home(tmp_path)
    assert hookstore.hooks_path(home) in items_model.source_paths(rd, home)
    assert item_records.records_path(home) in items_model.source_paths(rd, home)


def test_the_report_header_comes_from_the_stream(tmp_path):
    """F945 step 4: the header the Messages page shows beside those rows is the stream's too —
    it was read straight off `audit/report.json` while the rows beside it came from the stream,
    one surface drawing its two halves from two sources, which is the divergence this
    unification exists to end, and the file is rewritten whole by a routine that may be mid-run.
    """
    home, _rd = _home(tmp_path)
    _observe(home, {"id": "F1", "status": "open", "title": "t", "detail": "d"})
    header = item_records.read_header(home)
    assert header == {"run_id": "self-audit:20261204-000000",
                      "generated": "2026-12-04T01:00:00+01:00",
                      "since": {"commit": "abc"}, "summary": ""}


def test_the_header_is_served_with_the_report_file_gone(tmp_path):
    """The claim made falsifiable, the way step 3's was: no file, and the header still answers."""
    home, rd = _home(tmp_path)
    _observe(home, {"id": "F1", "status": "open", "title": "t", "detail": "d"})
    report_file = rd / "audit" / "report.json"
    assert not report_file.exists()           # never written in this fixture
    memo.reset()
    assert (item_records.read_header(home) or {})["run_id"] == "self-audit:20261204-000000"


def test_the_header_carries_the_reports_summary(tmp_path):
    """`summary` joined the provenance in this step. The three fields before it were enough for
    the record store and NOT for the served header, so a cutover without it would have dropped
    a field the page shows — the one way this change could have been a loss."""
    home, _rd = _home(tmp_path)
    item_records.observe(home, {**_report([{"id": "F1", "status": "open", "title": "t",
                                            "detail": "d"}]),
                                "summary": "two findings, one shipped"})
    assert (item_records.read_header(home) or {})["summary"] == "two findings, one shipped"


def test_the_newest_observation_is_the_header(tmp_path):
    """Every observation stamps its provenance onto every row it saw, so the header is the
    newest one — not whichever record happens to come first out of the fold."""
    home, _rd = _home(tmp_path)
    item_records.observe(home, {**_report([{"id": "F1", "status": "open", "title": "t",
                                            "detail": "d"}]),
                                "run_id": "self-audit:older", "summary": "older"},
                         at="2026-12-01T01:00:00+01:00")
    item_records.observe(home, {**_report([{"id": "F2", "status": "open", "title": "t",
                                            "detail": "d"}]),
                                "run_id": "self-audit:newer", "summary": "newer"},
                         at="2026-12-05T01:00:00+01:00")
    header = item_records.read_header(home) or {}
    assert (header["run_id"], header["summary"]) == ("self-audit:newer", "newer")


def test_a_malformed_since_reaches_the_page_as_an_object(tmp_path):
    """The header's fields are NORMALIZED, not passed through. `since` is an object the page
    indexes into, and self-audit writes the report by hand — a scalar there would have been a
    TypeError on the page rather than a missing line. The file read this replaced normalized
    it; the stream read has to as well, or the cutover would quietly drop a safety the old
    reader had. (Found by the red-first harness: the guard proved NOTHING until this existed.)
    """
    home, _rd = _home(tmp_path)
    # Written as a HOOK directly, because `observe` normalizes `since` on the way in: the read
    # side's own normalization is therefore unreachable through the writer, and the red-first
    # harness said so by proving nothing. What it still guards is a row the writer did not
    # produce — a hand-edited stream, or one written before the provenance had this shape — and
    # the stream is append-only history that a later reader must survive.
    hookstore.write(home, entry_hook(
        item_id="F1", kind="finding",
        entry={"id": "F1", "status": "open", "title": "t", "detail": "d"},
        report={"run_id": "self-audit:20261204-000000", "generated": "g",
                "since": "a hand-written string", "summary": "s"},
        ts="2026-12-05T01:00:00+01:00"))
    memo.reset()
    header = item_records.read_header(home) or {}
    assert header["since"] == {}
    assert header["run_id"] == "self-audit:20261204-000000"      # the rest still answers


def test_an_instance_with_no_observation_has_no_header(tmp_path):
    """Not an empty dict: the page distinguishes "no report yet" from "a report saying
    nothing", and it did so by the file's absence before this."""
    home, _rd = _home(tmp_path)
    assert item_records.read_header(home) is None


def test_the_served_items_payload_carries_the_streams_header(api_client, make_routine):
    """End to end through the route the page calls, since that is where the two halves meet."""
    make_routine(slug=item_records.SELF_AUDIT_SLUG)
    client, tmp = api_client
    home = tmp / "routines"
    item_records.observe(home, {**_report([{"id": "F4", "status": "open", "title": "served",
                                            "detail": "d", "owner": "self-audit"}]),
                                "summary": "from the stream"})
    memo.reset()

    payload = client.get("/api/items").json()
    assert payload["report"]["summary"] == "from the stream"
    assert payload["report"]["run_id"] == "self-audit:20261204-000000"
    assert payload["report"]["since"] == {"commit": "abc"}
    assert "findings" not in payload["report"]     # the arrays ARE the items, not the header
    assert "F4" in {i["id"] for i in payload["items"]}


def test_no_item_surface_opens_the_report_file_any_more(tmp_path, monkeypatch):
    """The step's whole claim in one assertion: with the header cut over, `report.json` is
    opened by NO reading of this engine's item surfaces."""
    home, rd = _home(tmp_path)
    (rd / "audit" / "report.json").write_text(json.dumps(_report([])), encoding="utf-8")
    _observe(home, {"id": "F8", "status": "open", "title": "t", "detail": "d"})
    opened: list[str] = []
    real = Path.read_text

    def spy(self: Path, *a: object, **k: object) -> str:
        opened.append(str(self))
        return real(self, *a, **k)      # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", spy)
    memo.reset()
    item_records.read_records(home)
    item_records.read_header(home)
    assert not [p for p in opened if p.endswith("audit/report.json")], opened


def test_the_fold_and_the_writer_agree_after_a_departure(tmp_path):
    """A departure is derived from the `observed` row rather than written per id, so it is the
    part of the record shape most easily lost by a read that folds instead of loading.
    """
    home, _rd = _home(tmp_path)
    _observe(home, {"id": "F1", "status": "open", "title": "t", "detail": "d"},
             {"id": "F2", "status": "open", "title": "t", "detail": "d"})
    _observe(home, {"id": "F1", "status": "open", "title": "t", "detail": "d"})

    served = item_records.read_records(home)
    assert served["F2"]["left"], "the departure is served"
    assert served == rebuild(home) == item_records.read_file_records(home)
