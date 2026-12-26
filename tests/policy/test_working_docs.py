"""What may stand in the two documents every agent works FROM: CLAUDE.md is the working tier, one
line per contract, and docs/designs.md is an order book for the builder, never a question."""

import re

from tree_index import ROOT

CLAUDE_MD_MAX = 300


def test_claude_md_stays_the_working_tier():
    """The long form of a contract is docs/contracts.md."""
    lines = len((ROOT / "CLAUDE.md").read_text(encoding="utf-8").splitlines())
    assert lines <= CLAUDE_MD_MAX, f"CLAUDE.md is {lines} lines (max {CLAUDE_MD_MAX})"


def test_designs_md_holds_orders_never_open_questions():
    """Its only reader is the builder, so a question parked there reaches nobody who could answer
    it. A question is a self-audit `D` row, which the operator's Decisions page shows; the entry
    is written here once the answer exists."""
    text = (ROOT / "docs" / "designs.md").read_text(encoding="utf-8")
    asked = [h for h in re.findall(r"^## (.+)$", text, flags=re.MULTILINE)
             if re.match(r"(?i)(decide|question|open question|undecided)\b", h)]
    assert not asked, f"open questions parked in docs/designs.md (ask them as D rows): {asked}"
