"""Every version of self-audit's report is observed onto the hook stream, so no row it ever carried can
vanish: what is written each time, what counts as a loss, and that the record file is the
stream folded."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from item_home import item_home, report, row
from rsched.hooks import store as hookstore
from rsched.items import records
from rsched.items.records import SOURCE

#: A record from before the stream carried any.
OLD = {"F1": {"kind": "finding", "entry": row("F1", severity="problem", owner="self-audit"),
              "report": {"run_id": "self-audit:1", "generated": "g", "since": {}},
              "seen": "2026-11-01T01:00:00+01:00", "left": ""},
       "F2": {"kind": "finding", "entry": row("F2", "settled"), "report": {},
              "seen": "2026-10-01T01:00:00+01:00", "left": "2026-10-02T01:00:00+01:00"}}


@pytest.fixture
def home(tmp_path) -> Path:
    return item_home(tmp_path)


def _entries(home: Path) -> list[str]:
    """The ids of the rows written whole, in stream order."""
    return [h.id for h in hookstore.read_hooks(home) if h.source == SOURCE and h.id]


def test_the_record_file_is_the_stream_folded(home):
    """After every observation, a row that changed, one that left and one that returned among them. The
    file is read as a file here: the ordinary read is the fold itself, and would agree with
    whatever it was."""
    first, second = row("F1", owner="scheduler-builder"), row("D1", "settled", options=["x"])
    for rows in ([first], [{**first, "status": "in_progress"}], [row("F2")], [first]):
        records.observe(home, report(*rows, decisions=(second,)))
        assert records.read_file_records(home) == records.rebuild(home)
    assert set(records.rebuild(home)) == {"F1", "F2", "D1"}


def test_only_a_changed_row_is_written_whole(home):
    """The report is rewritten several times a day and hardly any of its rows change, so an observation
    names the rest by id: the stream does not grow by the ledger every night."""
    records.observe(home, report(row("F1"), row("F2")))
    records.observe(home, report(row("F1"), row("F2")))
    records.observe(home, report(row("F1", "addressed"), row("F2")))
    assert _entries(home) == ["F1", "F2", "F1"]
    observed = [h for h in hookstore.read_hooks(home) if h.source == SOURCE and not h.id]
    assert [h.payload["ids"] for h in observed] == [["F1", "F2"]] * 3


def test_a_row_dropped_while_live_is_a_loss(home):
    """It is what the watch reports. A settled one may go, and both are stamped with when they left."""
    records.observe(home, report(row("F1"), row("F2", "settled")))
    left = "2026-12-05T01:00:00+01:00"
    assert records.observe(home, report(row("F3")), at=left) == ["F1"]
    folded = records.rebuild(home)
    assert {i: r["left"] for i, r in folded.items()} == {"F1": left, "F2": left, "F3": ""}


def test_a_report_without_rows_is_no_departure(home):
    """An empty or half-written file has dropped nothing."""
    records.observe(home, report(row("F1")))
    assert records.observe(home, report()) == []
    assert records.rebuild(home)["F1"]["left"] == ""


def test_a_row_that_returns_has_not_left(home):
    """Unchanged, or as what it is now: here one left as a finding and came back a settled decision."""
    records.observe(home, report(row("F1"), row("D7")))
    records.observe(home, report(row("D8")))
    records.observe(home, report(row("F1"), decisions=(
        row("D7", "settled", options=["a", "b"]),)))
    folded = records.rebuild(home)
    assert (folded["F1"]["left"], folded["D7"]["left"]) == ("", "")
    assert (folded["D7"]["kind"], folded["D7"]["entry"]["status"]) == ("decision", "settled")


def test_the_history_from_before_the_stream_is_carried_over_once(home, monkeypatch):
    """Verbatim, a departure with it. The file is read for that by the first observation alone; once
    the stream holds an item it is never asked again."""
    records.records_path(home).write_text(json.dumps(OLD), encoding="utf-8")
    reads: list[Path] = []
    real = records.read_file_records
    monkeypatch.setattr(records, "read_file_records", lambda h: reads.append(h) or real(h))
    records.observe(home, report(row("F9")), at="2026-12-05T01:00:00+01:00")
    records.observe(home, report(row("F9")))
    assert _entries(home) == ["F2", "F1", "F9"]
    assert reads == [home]
    folded = records.rebuild(home)
    assert folded["F2"] == OLD["F2"]
    assert folded["F1"] == {**OLD["F1"], "left": "2026-12-05T01:00:00+01:00"}


def test_a_failed_write_to_the_stream_refuses_the_observation(home, monkeypatch):
    """The file must never be ahead of what it is derived from."""
    def refuse(*_a, **_k):
        raise OSError("the control directory is read-only")

    monkeypatch.setattr(hookstore, "write", refuse)
    with pytest.raises(OSError):
        records.observe(home, report(row("F1")))
    assert records.read_file_records(home) == {}
