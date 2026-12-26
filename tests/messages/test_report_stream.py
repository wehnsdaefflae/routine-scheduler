"""The hook stream is where reports are read and decided from. `reports.jsonl` is its projection,
written for readers outside the engine and never read by it."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from helpers import hook_of_row
from rsched.core.paths import read_jsonl
from rsched.engine.assists import predicates
from rsched.messages.reports.disposal import Disposal
from rsched.messages.reports.ledger import file_report, read_reports, reports_path, rows_for
from rsched.messages.reports.threads import ThreadCapError, still_owed

ROWS = [
    {"id": "R1", "ts": "2026-07-19T21:20:06+02:00", "routine": "a", "run_id": "a:1",
     "title": "t", "detail": "d"},
    {"id": "R2", "ts": "2026-07-20T10:00:00+02:00", "routine": "a", "run_id": "a:2",
     "title": "t", "detail": "d", "target": "b"},
    {"id": "R3", "ts": "2026-07-21T10:00:00+02:00", "routine": "a", "run_id": "a:3",
     "title": "t", "detail": "d", "target": "b", "answers": "R2", "closes": True},
    {"id": "R4", "ts": "2026-07-22T10:00:00+02:00", "routine": "a", "run_id": "a:4",
     "title": "t", "detail": "d", "supersedes": ["R1"], "settles": ["R1"]},
    {"id": "R2", "event": "delivered", "ts": "2026-07-23T10:00:00+02:00", "run_id": "b:1"},
    {"id": "R1", "event": "superseded", "ts": "2026-07-24T10:00:00+02:00", "by": "R4",
     "to": "b"},
    {"id": "R5", "event": "retracted", "ts": "2026-07-25T10:00:00+02:00"},
    # A shape the write path corrects by dropping `closes`: with nothing to complete, it says
    # nothing. A row on disk still reads back as what it says.
    {"id": "R6", "ts": "2026-08-29T13:39:33+02:00", "routine": "a", "run_id": "a:9",
     "title": "t", "detail": "d", "closes": True},
]


@pytest.mark.parametrize("row", ROWS, ids=[f"{r['id']}-{r.get('event') or 'filing'}"
                                           for r in ROWS])
def test_every_row_shape_survives_the_round_trip(row):
    """The projection is invertible, so a report on disk can be carried into the stream instead
    of being reconstructed.
    """
    assert rows_for(hook_of_row(row)) == row


def test_a_close_with_nothing_to_complete_is_corrected_where_it_is_written():
    """Only there: a reader that applied the same correction would rewrite history."""
    written = Disposal(closes=True)
    assert written.closes is False and written.closes_dropped is True


@pytest.fixture
def home(tmp_path):
    (tmp_path / "routines" / ".control").mkdir(parents=True)
    return tmp_path / "routines"


def _file(home: Path, n: int, *, sender: str = "a", target: str = "b", **fields) -> list[str]:
    """One report filed as a run files it, which returns the ids it superseded."""
    filed = file_report(home, routine=sender, run_id=f"{sender}:{n}", title=f"t{n}", detail="d",
                        target=target, **fields)
    assert filed is not None, "the filing was refused"
    return sorted(filed[2])


def _served(home: Path) -> list[str]:
    return [row["id"] for row in read_reports(reports_path(home))]


def test_a_filing_is_visible_to_the_very_next_read(home):
    """The read is memoized, and the hook is written before the projection: watched by the
    projection alone, it would serve a fold from before the newest filing."""
    for n in (1, 2):
        _file(home, n)
        assert _served(home) == [f"R{i}" for i in range(1, n + 1)]


def test_the_stream_is_served_whatever_the_projection_holds(home, monkeypatch):
    """A row only the projection has is no report, and one it lacks still is: it is not opened."""
    _file(home, 1)
    _file(home, 2)
    ledger = reports_path(home)
    (kept,) = [row for row in read_jsonl(ledger) if row["id"] == "R1"]
    ledger.write_text("".join(json.dumps(row) + "\n" for row in (kept, {**kept, "id": "R9"})),
                      encoding="utf-8")
    opened: list[str] = []
    real = Path.open
    monkeypatch.setattr(Path, "open",
                        lambda p, *args, **kw: opened.append(p.name) or real(p, *args, **kw))
    assert _served(home) == ["R1", "R2"]
    assert opened and ledger.name not in opened


def test_the_open_thread_cap_counts_the_stream(home):
    """A superseded report is no open thread, and an emptied projection closes none."""
    _file(home, 1)
    _file(home, 2)
    assert _file(home, 3, supersedes=("R1", "R2")) == ["R1", "R2"]
    _file(home, 4)
    _file(home, 5)
    reports_path(home).write_text("", encoding="utf-8")
    with pytest.raises(ThreadCapError) as refused:
        _file(home, 6)
    assert refused.value.open_ids == ["R3", "R4", "R5"]


def test_what_holds_a_finish_is_what_the_stream_says_is_owed(home):
    """A run may not end on a delivered report it never answered; the one it closed is not owed."""
    _file(home, 1)
    _file(home, 2)
    _file(home, 1, sender="b", target="a", disposal=Disposal(answers="R1", closes=True))
    reports_path(home).write_text("", encoding="utf-8")
    assert still_owed(read_reports(reports_path(home)), ["R1", "R2"]) == ["R2"]
    for delivered, holds in ((["R1", "R2"], True), (["R1"], False)):
        situation = SimpleNamespace(ctx=SimpleNamespace(
            reports_open=delivered, routine=SimpleNamespace(slug="b"),
            server=SimpleNamespace(routines_home=home)), loop=SimpleNamespace())
        assert predicates.unclosed_delivered_report(situation) is holds
