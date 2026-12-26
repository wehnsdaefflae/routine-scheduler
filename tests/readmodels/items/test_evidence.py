"""A finding's evidence is served as a list of citations, whatever shape the hand-written ledger holds."""

from __future__ import annotations

import pytest

from item_home import item_home, report, row, served
from rsched.items import records


@pytest.mark.parametrize(("written", "citations"), [
    ("rows.py:63; the served rows, not the ledger", ["rows.py:63; the served rows, not the ledger"]),
    (["reads.py", "F200", 7], ["reads.py", "F200", "7"]),
    ({"commit": "3f1ad0f8", "log": "fast.log"}, ["commit: 3f1ad0f8", "log: fast.log"]),
    (None, []), ("", []), ("   ", []), ([], []), (["", "  "], [])])
def test_evidence_is_a_list_of_citations(tmp_path, written, citations):
    """A sentence is one of them and not one per character, a map keeps both halves, and what is empty is
    none."""
    home = item_home(tmp_path)
    records.observe(home, report(row("F1", evidence=written)))
    assert served(home)["F1"]["evidence"] == citations
