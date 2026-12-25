"""A finding's `evidence` as the item shape declares it (`readmodels/items/rows.evidence_list`):
a string is ONE citation, because `[str(e) for e in value]` iterates a string into characters and
served a prose row as dozens of single-letter entries — the Items page renders one `ref-tag` per
element, so F973's 102-character sentence became 102 tags while the ledger on disk was fine.
"""

from __future__ import annotations

from rsched.readmodels.items.rows import Trail, evidence_list, recorded_item

REPORT = {"run_id": "self-audit:20261129-000000", "generated": "2026-11-29T00:00:00+00:00",
          "since": {"commit": "abc1234"}}


def test_a_prose_string_is_one_citation_not_one_per_character():
    said = "R3795; readmodels/items/rows.py:63; the served projection, not the ledger"

    assert evidence_list(said) == [said]


def test_a_list_of_citations_is_unchanged():
    """The declared shape still passes through, including coercion of a non-string element."""
    assert evidence_list(["src/rsched/web/runs/api_runs.py", "F200", 7]) == [
        "src/rsched/web/runs/api_runs.py", "F200", "7"]


def test_nothing_at_all_is_an_empty_list():
    for value in (None, "", "   ", [], ["", "  "]):
        assert evidence_list(value) == [], value


def test_a_mapping_keeps_both_halves_of_each_entry():
    """A row written as a mapping used to serve its KEYS alone — the citation without its value."""
    assert evidence_list({"commit": "3f1ad0f8", "log": "fast.log"}) == [
        "commit: 3f1ad0f8", "log: fast.log"]


def test_the_served_item_carries_the_whole_sentence():
    """End to end through the projection the Items page reads, which is where it was observed."""
    said = "rows.py:63 iterates the string; 44 of 498 findings hold one"
    entry = {"id": "F973", "severity": "problem", "status": "in_progress",
             "title": "a free dict inside a strict patch", "detail": "-", "evidence": said}

    item = recorded_item(
        "F973", {"kind": "finding", "entry": entry, "report": REPORT, "left": ""}, Trail())

    assert item["evidence"] == [said]
    assert len(item["evidence"]) == 1, "one citation, not one per character"
