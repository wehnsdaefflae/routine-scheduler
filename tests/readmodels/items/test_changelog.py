"""Self-audit's changelog joined to the items it names: every row of a file written by hand, an explicit link
before one read out of prose, and the newest first."""

from __future__ import annotations

import json

from rsched.readmodels.items import changelog


def _row(n: int, **fields) -> dict:
    return {"ts": f"2026-07-2{n}T10:00:00+00:00", "commit": f"c{n}", **fields}


def _links(*rows: dict) -> dict[str, list[tuple[str, str]]]:
    return {item: [(e["commit"], e["link"]) for e in entries]
            for item, entries in changelog.addressed_by_id(list(rows)).items()}


def test_compact_and_pretty_printed_rows_are_read_alike(tmp_path):
    """A reader of lines would drop every row that takes several. A cut tail ends the walk and keeps what
    came before it; no file is no row."""
    path = tmp_path / "changelog.jsonl"
    assert changelog.read(path) == []
    rows = [_row(0), _row(1, title="over several lines"), _row(2)]
    path.write_text("\n".join([json.dumps(rows[0]), json.dumps(rows[1], indent=2),
                               json.dumps(rows[2]), '{"ts": "2", "comm']), encoding="utf-8")
    assert changelog.read(path) == rows


def test_a_row_names_its_items_or_they_are_read_out_of_its_prose(tmp_path):
    """And the link says which. One that names its items is not searched for more; a report is linked by
    name alone, and a row about no item links none."""
    assert _links(_row(0, summary="F9 fixed the thing, as R7 asked"),
                  _row(1, title="D9 settled", summary="F9 revisited"),
                  _row(2, items=["F1", " r2 "], summary="and F5 is untouched"),
                  _row(3, summary="a change naming no item at all")) == {
        "F9": [("c1", "best-effort"), ("c0", "best-effort")], "D9": [("c1", "best-effort")],
        "F1": [("c2", "explicit")], "R2": [("c2", "explicit")]}


def test_an_id_has_no_highest_number():
    """A pattern with one would match nothing of a longer id, and its links would end."""
    assert list(_links(_row(0, summary="D10000 settled"))) == ["D10000"]


def test_the_history_is_newest_first_by_instant():
    """Across the end of summer time the stamps' text sorts the other way round."""
    before, after = "2026-10-25T02:30:00+02:00", "2026-10-25T02:10:00+01:00"
    assert [e["ts"] for e in changelog.addressed_by_id(
        [{"ts": before, "items": ["F7"]}, {"ts": after, "items": ["F7"]}])["F7"]] == [after, before]


def test_two_items_one_changelog_row_names_are_listed_in_a_fixed_order():
    """They share a moment, so the index lists them in the order the join names them: one that
    differed between processes would shuffle the page."""
    row = {"ts": "2026-07-27T10:00:00+00:00", "items": ["R5", "F5", "D5", "F40", "D7"]}
    assert list(changelog.addressed_by_id([row])) == ["D5", "D7", "F40", "F5", "R5"]
