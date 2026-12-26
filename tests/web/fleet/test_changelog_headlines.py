"""The changelog rows of `GET /api/items` carry the one line the page renders, not the release prose
behind it, which made the answer too long for its readers.
"""

from __future__ import annotations

import json

import pytest

from rsched.web.fleet.api_items import CHANGELOG_SUMMARY_CHARS, changelog_headlines

LONG = ("F999 — the headline a reader scans.\n\nThen more lines of release prose.\n"
        + "filler that nobody on this page ever sees. " * 40)


def _headline(summary: str) -> str:
    [row] = changelog_headlines([{"summary": summary}])
    return row["summary"]


def test_a_long_entry_is_its_first_line_and_says_it_goes_on():
    """An unmarked cut would read as the whole entry."""
    line = _headline(LONG)
    assert line.startswith("F999 — the headline a reader scans.")
    assert "filler" not in line and "…" in line


@pytest.mark.parametrize("summary", ["one line and that is all", "one line and that is all\n",
                                     "\none line and that is all\n\n"])
def test_a_complete_entry_is_not_marked_as_cut(summary):
    assert _headline(summary) == "one line and that is all"


def test_one_enormous_line_is_cut_as_well():
    assert len(_headline("x" * 5000)) <= CHANGELOG_SUMMARY_CHARS + 1


def test_every_other_key_of_the_row_survives():
    """A reader joins a change to what it addressed by them."""
    row = {"ts": "t", "commit": "c", "run_id": "r", "items": ["D1"], "repo": "x",
           "version": "0.1.0", "done": ["D1"], "summary": LONG}
    [light] = changelog_headlines([row])
    assert {**light, "summary": LONG} == row


def test_a_page_of_release_prose_shrinks_to_a_fraction():
    rows = [{"ts": "t", "commit": "c" * 40, "run_id": "r" * 15, "items": ["D1", "F2"],
             "summary": LONG} for _ in range(60)]
    assert len(json.dumps(changelog_headlines(rows))) < len(json.dumps(rows)) / 3
