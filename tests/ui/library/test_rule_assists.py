"""The Library's list says what a rule does at run time, beside what it asks for in prose."""

from __future__ import annotations

import pytest
import yaml
from playwright.sync_api import expect


@pytest.mark.parametrize(("assist", "said"), [
    ({"payload": "remind"}, "observation · remind"),
    ({"payload": "action", "perform": {"kind": "util", "name": "code-search",
                                       "args": ["map", "--json"]}},
     "observation · performs util:code-search map --json"),
    ({"payload": "action", "perform": {"kind": "script", "name": "check"}},
     "observation · performs script:check"),
    ({"payload": "action", "perform": {"kind": "read_file", "path": "state/plan.md"}},
     "observation · performs read_file path=state/plan.md"),
    ({"payload": "action", "perform": {"kind": "read_rule", "name": "ask-policy"}},
     "observation · performs read_rule name=ask-policy")],
    ids=["reminds", "util", "script", "read-file", "read-rule"])
def test_a_rules_row_names_what_it_does_at_run_time(ui, ui_page, assist, said):
    """A rule that acts is told apart from one that speaks, and the action is named: that it acts
    says nothing about what will run in every routine that practises it."""
    front = yaml.safe_dump({"tags": ["a"], "assists": [
        {"id": "a", "moment": "observation", "predicate": "repeated-failure",
         "line": "look before the third try", **assist}]})
    (ui.tmp / "library" / "rules" / "acts-here.md").write_text(
        f"---\n{front}---\n# rule: acts-here — looks first\n\nLook first.\n", encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/library")
    chip = ui_page.locator("tr", has_text="acts-here").locator(".chip:not(.failed)")
    expect(chip).to_have_text(said)
    expect(chip).to_have_attribute("title", "look before the third try")
