"""A row names what it is about, and the name is the way to it: a util, a rule and a reminder link to
their own page, a rule that fired says so in the open, and the action's source stands under it, lit
and exact."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from transcript_page import action, mount, observation
from viewports import PHONE

SOURCE = {"kind": "util", "name": "websearch", "args": ["quantum", "--json"],
          "timeout_s": 300, "all": True, "model": None, "say": "searching for the paper",
          "remind_feedback": {"id": "rem-1", "label": "would_have"}}

INKS = """(pre) => {
  const of = (sel) => getComputedStyle(pre.querySelector(sel)).color;
  return { ground: getComputedStyle(pre).backgroundColor, text: getComputedStyle(pre).color,
           key: of('.tok-key'), string: of('.tok-str'), number: of('.tok-num'),
           punctuation: of('.tok-punc'), literal: of('.tok-const') };
}"""


def test_an_actions_source_is_lit_exact_and_fits_a_phone(ui, ui_page):
    """The fold holds the action to the letter, because it is copied from. Each kind of word has an
    ink of its own, told from the others and from the ground, and a long line scrolls inside the
    fold and not with the page."""
    ui_page.set_viewport_size(PHONE)
    box = mount(ui, ui_page, [{**action(1), "payload": SOURCE}])
    box.locator("details.raw").evaluate("d => { d.open = true; }")
    fold = box.locator("details.raw pre.hl-json")
    assert fold.text_content() == json.dumps(SOURCE, indent=1)
    inks = fold.evaluate(INKS)
    text = inks.pop("text")
    assert len(set(inks.values())) == len(inks), f"two kinds of word share an ink: {inks}"
    assert inks["key"] != text, "a key reads as ordinary text"
    turn = box.locator(".turn").bounding_box()
    assert turn["width"] <= PHONE["width"] + 1, turn
    assert ui_page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"] + 1


def test_a_named_thing_links_to_its_page_and_a_catalog_does_not(ui, ui_page):
    """The link is the name alone, without the arguments beside it; reading the list of rules names
    no rule."""
    acts = mount(ui, ui_page, [
        action(1, {"name": "websearch", "args": ["quantum"]}),
        action(2, {"kind": "read_rule", "name": "fix-the-cause"}),
        action(3, {"kind": "read_rule", "name": "list"})]).locator(".turn .act")
    util = acts.nth(0).locator("a.concept-link")
    expect(util).to_have_attribute("href", "#/library/util/websearch")
    expect(util).to_have_text("websearch")
    expect(acts.nth(0)).to_contain_text("quantum")
    expect(acts.nth(1).locator("a.concept-link")).to_have_attribute(
        "href", "#/library/rule/fix-the-cause")
    expect(acts.nth(2).locator("a.concept-link")).to_have_count(0)


def test_a_reminders_id_links_to_its_row_where_the_routine_is_known(ui, ui_page):
    """Both side fields that name a reminder lead to its own row on the routine's page. Without a
    routine there is no such page, so the id is shown and links nowhere, while the util's name still
    does."""
    turn = action(1, {
        "name": "fs-ops", "args": ["mv", "a", "b"],
        "remind": {"op": "revise", "id": "rem-mv", "regex": "^util:fs-ops mv ",
                   "description": "it overwrites the destination", "scope": "local"},
        "remind_feedback": {"id": "rem-mv", "label": "would_have"}})
    known = mount(ui, ui_page, [turn], box="known", slug="uir")
    links = known.locator(".note a.concept-link")
    expect(links).to_have_count(2)
    for i in range(2):
        expect(links.nth(i)).to_have_attribute("href", "#/changes/uir?rem=rem-mv")
        expect(links.nth(i)).to_have_text("rem-mv")
    for words in ("^util:fs-ops mv ", "it overwrites the destination", "would_have"):
        expect(known).to_contain_text(words)

    unknown = mount(ui, ui_page, [turn], box="unknown")
    expect(unknown.locator(".note a.concept-link")).to_have_count(0)
    expect(unknown.locator(".act a.concept-link")).to_have_count(1)
    expect(unknown.locator("code.rem-id")).to_have_count(2)
    expect(unknown).not_to_contain_text("undefined")


def test_a_rule_that_fired_is_named_outside_the_folded_result(ui, ui_page):
    """A rule that held an action, or spoke to a result, stands beside the row with a link to its
    prose and the assist that fired, readable without a click. The row keeps its own state, and a
    row no rule touched has no such line."""
    fine = {"kind": "util", "name": "websearch", "exit": 0, "stdout": "ok"}
    turns = mount(ui, ui_page, [
        action(1), observation(1, {
            "kind": "assist_hold", "action": "write_file path=/repo/x",
            "lines": ["commit a checkpoint before the first edit"],
            "assists": ["git-checkpoint/undo-point"]}),
        action(2), observation(2, {**fine, "assists": ["verify-independently/read-it-back"]}),
        action(3), observation(3, fine)]).locator(".turn")
    for i, (rule, assist, state) in enumerate((
            ("git-checkpoint", "undo-point", "obs-held"),
            ("verify-independently", "read-it-back", "obs-ok"))):
        fired = turns.nth(i).locator("[data-rule-fire]")
        expect(fired).to_be_visible()
        expect(fired).to_contain_text(assist)
        expect(fired.locator("a.concept-link")).to_have_attribute("href", f"#/library/rule/{rule}")
        expect(fired.locator("a.concept-link")).to_have_text(rule)
        fold = turns.nth(i).locator("details.obs-collapse")
        expect(fold).to_have_class(f"obs-collapse {state}")
        assert fold.evaluate("(d) => d.open") is False
        expect(turns.nth(i).locator("details [data-rule-fire]")).to_have_count(0)
    expect(turns.nth(2).locator("[data-rule-fire]")).to_have_count(0)
