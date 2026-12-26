"""The conversations view uses the run page's layout: the conversation list and the artifacts ride
the run page's two rails, beside the chat at every width that fits them."""
from __future__ import annotations

import re
from pathlib import Path

from class_survey import css_rules

STATIC = Path(__file__).resolve().parents[2] / "static"

#: the mid-width regime's own query, found by its shape so a breakpoint move is not a failure
MID_QUERY_RE = re.compile(r"@media \(min-width: \d+px\)")


def _selects(rules: str, selector: str) -> bool:
    """`selector` as a whole token: `.pane-rail` is not present because `.pane-railing` is."""
    return re.search(re.escape(selector) + r"(?![\w-])", rules) is not None


def test_conversations_mounts_run_rails():
    src = (STATIC / "views" / "conversations" / "page.js").read_text(encoding="utf-8")
    assert 'class: "run-rail left"' in src, "conversation list must ride a left run-rail"
    assert 'class: "run-rail"' in src, "state/tasks/artifacts must ride the right run-rail"
    for gone in ("conv-layout", "pane-handle", "pane-fold", "pane-rail",
                 "conv-pane-widths", "conv-pane-collapsed"):
        assert gone not in src, f"legacy three-pane grid resurfaced: {gone}"


def test_dom_order_list_chat_artifacts():
    """List left of the chat, artifacts right of it — in stacked mode the list lands
    above the chat and the artifacts below, in grid mode the columns fall out naturally."""
    src = (STATIC / "views" / "conversations" / "page.js").read_text(encoding="utf-8")
    assert "view.append(sideRail, main, artRail)" in src, \
        "rail DOM order must be list, chat, artifacts"


def test_css_styles_both_rail_positions():
    rules = css_rules((STATIC / "styles" / "rail.css").read_text(encoding="utf-8"))
    assert ".run-rail {" in rules
    assert _selects(rules, ".run-rail.left"), \
        "the left rail variant must be styled (fixed left margin)"
    for gone in (".conv-layout", ".pane-handle", ".pane-fold", ".pane-rail"):
        assert not _selects(rules, gone), f"stale CSS for the removed grid: {gone}"


def test_the_run_views_routine_list_is_a_menu_not_a_column():
    """The routine list beside a run is the OTHER RUNS menu in the run's head, so the transcript
    keeps the page's width."""
    src = (STATIC / "views" / "run" / "other-runs.js").read_text(encoding="utf-8")
    assert "moreMenu(" in src and '"Other runs"' in src, "the routine list rides a menu"
    assert "run-rail left" not in src, "the run page mounts no left rail"
    rules = css_rules((STATIC / "styles" / "rail.css").read_text(encoding="utf-8"))
    assert ".run-view:has(> .run-rail.left)" not in rules, "no left column is left behind"


def test_rails_persist_at_mid_widths():
    """Below the fixed-margin width the rails REMAIN beside the chat: a sticky three-column grid,
    with the view freed from the reading column."""
    css = (STATIC / "styles" / "rail.css").read_text(encoding="utf-8")
    blocks = [css[m.end():].split("@media", 1)[0] for m in MID_QUERY_RE.finditer(css)]
    block = next((b for b in blocks if "main:has(.conv-view)" in b), "")
    assert block, "shared rail grid regime missing"
    assert "main:has(.conv-view), main:has(.run-view) { max-width: none; }" in block, \
        "both views must escape the reading column through selectors that can match"
    # the comment above the rule NAMES the dead selector to explain it; strip comments first
    assert "main.conv-view" not in css_rules(css), "the dead element selector must not come back"
    assert "display: grid" in block, "mid widths must lay the rails out as grid columns"
    assert "position: sticky" in block, "grid rails must stick (remain on scroll)"
