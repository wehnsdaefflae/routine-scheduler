"""An answer to a decision is on its item at once, not when self-audit's next report words it."""

from __future__ import annotations

import pytest

from helpers import seed_report
from item_home import item_home, report, row, served
from rsched.core.paths import atomic_write_json
from rsched.items.records import SELF_AUDIT_SLUG

ANSWERED = "2026-10-25T02:10:47+01:00"


@pytest.mark.parametrize(("status", "recorded", "marker", "queued", "resolution"), [
    pytest.param("open", "", ANSWERED, "withhold", "withhold", id="his-own-words-while-they-wait"),
    pytest.param("open", "", ANSWERED, "", f"answered {ANSWERED}", id="when-he-answered-once-read"),
    pytest.param("settled", "leave as-is", ANSWERED, "withhold", "leave as-is",
                 id="the-reports-wording-wins"),
    pytest.param("open", "", "", "", "", id="nothing-while-unanswered")])
def test_an_answered_decision_says_what_was_decided(tmp_path, status, recorded, marker, queued,
                                                    resolution):
    """A run that takes the message leaves the marker alone behind, and no words are invented for it.
    The status stays the report's: the work the answer authorized may not be done."""
    rdir = item_home(tmp_path) / SELF_AUDIT_SLUG
    seed_report(rdir, report(decisions=(
        row("D213", status, options=["withhold", "refuse"], resolution=recorded),)))
    atomic_write_json(rdir / "audit" / "decisions-answered.json",
                      {"D213": marker} if marker else {})
    if queued:
        atomic_write_json(rdir / "inbox" / "msg-audit-decision-a.json",
                          {"text": f"[AUDIT decision · D213] selected: {queued}", "ts": marker,
                           "via": "web-audit", "kind": "decision", "target": "D213",
                           "choice": queued, "raw": ""})
    item = served(rdir.parent)["D213"]
    assert (item["status"], item["resolution"]) == (status, resolution)
