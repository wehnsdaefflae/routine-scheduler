"""A routine's settings, saved from its page: what the page says was saved is what its routine.yaml
holds."""

from __future__ import annotations

import re

import yaml
from playwright.sync_api import expect

from ui_helpers import (
    round_trip,
    unfold,
    until,
    visible_toast,
)


def test_routine_page_saves(ui, ui_page):
    """Every control on the routine page edits ONE draft; the accept bar's one button sends it
    all. The page never reloads to show what landed."""
    ui_page.goto(f"{ui.url}/#/routine/uir")
    unfold(ui_page)
    ui_page.evaluate("window.__no_reload = true")
    desc = ui_page.locator('textarea[placeholder^="what this routine does"]')
    expect(desc).to_have_value("A test routine.")
    desc.fill("A sharper description.\nnow spanning two lines.")

    ui_page.locator("#sec-budgets + .panel input[data-budget=max_turns]").fill("42")
    ui_page.locator("#sec-budgets + .panel input[data-budget=max_turns]").press("Tab")

    # tags: the shared editor reports each change to the draft
    tag_input = ui_page.locator(".tags input")
    tag_input.fill("nightly")
    tag_input.press("Enter")
    expect(ui_page.locator(".tags .tag", has_text="nightly")).to_be_visible()

    # deliberation slider (Models → more): one arrow key moves the level in the draft
    delib_slider = ui_page.locator('.delib input[type="range"]')
    delib_slider.focus()
    delib_slider.press("ArrowRight")   # standard → deliberate

    # Switching a routine off is a choice of the SCHEDULE panel, not a separate checkbox beside
    # the cadence — the select's leading "Disabled" choice is the off switch, and the accept
    # writes it to the one key every reader reads, `enabled`.
    ui_page.locator("#sec-schedule + .panel div.row > select").first.select_option("disabled")

    # permissions: tick a doc on — it rides the same accept, cascade and all
    ui_page.locator('#sec-permissions + .panel .avail-row[data-ability="shell"] input').check()

    bar = ui_page.locator(".accept-bar")
    expect(bar.locator("[data-accept-count]")).to_have_text("7 changes")
    assert "tags" not in yaml.safe_load(
        (ui.routine_dir("uir") / "routine.yaml").read_text(encoding="utf-8"))
    bar.locator("[data-accept]").click()
    expect(visible_toast(ui_page)).to_contain_text("accepted")
    until(lambda: yaml.safe_load((ui.routine_dir("uir") / "routine.yaml")
                                 .read_text(encoding="utf-8")).get("tags") == ["nightly"],
          what="the accepted draft")
    expect(bar).to_be_hidden()
    round_trip(ui_page)
    assert ui_page.evaluate("window.__no_reload") is True

    raw = yaml.safe_load(
        (ui.routine_dir("uir") / "routine.yaml").read_text(encoding="utf-8"))
    assert raw["description"] == "A sharper description.\nnow spanning two lines."
    assert raw["budgets"]["max_turns"] == 42
    assert "shell" in raw["permissions"]
    # the off switch lands in the one key the firing path reads, with no second spelling in the
    # schedule beside it — and the cadence it had stays, for the day it is switched back on
    assert raw["enabled"] is False
    assert "disabled" not in raw["schedule"] and raw["schedule"]["cron"]
    assert "deliberation" not in raw   # tuning, not config — it lands in tuning.yaml
    tuning = yaml.safe_load(
        (ui.routine_dir("uir") / "tuning.yaml").read_text(encoding="utf-8"))
    assert tuning["deliberation"] == "deliberate"

    # removing the tag is a change too, saved by the next accept
    ui_page.locator(".tags .tag", has_text="nightly").locator(".x").click()
    expect(ui_page.locator(".tags .tag", has_text="nightly")).to_have_count(0)
    bar.locator("[data-accept]").click()
    until(lambda: not yaml.safe_load(
        (ui.routine_dir("uir") / "routine.yaml").read_text(encoding="utf-8")).get("tags"))


def test_routine_page_permission_help_and_doc_expand(ui, ui_page):
    """The permissions panel explains itself: a capability row says what it lets a run do, and a
    doc's row unfolds to the full text the run is given."""
    ui_page.goto(f"{ui.url}/#/routine/uir")
    unfold(ui_page)
    perm_panel = ui_page.locator("#sec-permissions + .panel")
    # capability rows explain themselves with examples (bare kind/util names told nothing).
    # The help rides the card of the doc that REQUIRES the capability, so it is asserted on
    # what this routine holds — util-authoring (config.base.DEFAULT_PERMISSIONS).
    # A card whose requirements are ALL MET folds its stack (the badge already said "ready"),
    # so this opens them; a card that will fail or needs a decision never folds.
    perm_panel.evaluate(
        "n => { for (const d of n.querySelectorAll('details.ability-more')) d.open = true; }")
    expect(perm_panel.get_by_text("pdf-stamp", exact=False)).to_be_visible()
    # an ability the routine does NOT hold is a catalogue row: no stack, no state, no alarm
    shell = perm_panel.locator('.avail-row[data-ability="shell"]')
    expect(shell).to_be_visible()
    expect(shell.locator(".dot")).to_have_count(0)

    # an ability card expands to the full library doc without flipping its checkbox
    row = perm_panel.locator('.ability[data-ability="util-authoring"]').first
    box = row.locator('input[type="checkbox"]')
    checked_before = box.is_checked()
    row.get_by_role("button", name="full description").click()
    expect(row.locator(".doc-expand-body")).to_be_visible()
    expect(row.locator(".doc-expand-body")).to_contain_text("one subject, one util")
    assert box.is_checked() == checked_before

    # a practised rule expands the same way
    rule_row = ui_page.locator(".rule-bound").first
    rule_row.get_by_role("button", name="full description").click()
    expect(rule_row.locator(".doc-expand-body")).to_be_visible()
    expect(rule_row.locator(".doc-expand-body")).not_to_be_empty()


def test_secret_exposure_panel_refreshes_on_decision(ui, ui_page):
    """A grant decided elsewhere shows in the open page's secret panel without a reload, on the bus
    event of that decision (F193)."""
    ui.seed_question("uir", "q-sec", "Expose secret FOO_TOKEN to routine 'uir'?",
                     mode="blocking", options=["approve", "decline"])
    ui_page.goto(f"{ui.url}/#/routine/uir")
    unfold(ui_page)
    expect(ui_page.locator(".panel", has_text="no secrets in the store yet")).to_be_visible()

    # the grant lands in routine.yaml (as the web decision handler persists it) …
    ry = ui.routine_dir("uir") / "routine.yaml"
    cfg = yaml.safe_load(ry.read_text(encoding="utf-8"))
    cfg["grants"] = {"secret:FOO_TOKEN": True}
    ry.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    # … and the decision resolves — the answer's bus event reaches the open page
    r = ui_page.request.post(f"{ui.url}/api/questions/q-sec/answer",
                             headers={"Authorization": "Bearer ui-test-token"},
                             data={"text": "approve"})
    assert r.ok
    row = ui_page.locator('[data-secret-row="FOO_TOKEN"]')
    expect(row).to_be_visible()
    expect(row.locator("select")).to_have_value("true")


def test_routine_page_rule_picker_binds_a_general_rule(ui, ui_page):
    """Ticking a library rule stages it, and the one accept records its SLUG: nothing is copied,
    because the prompt reads the prose from the library at boot."""
    import yaml
    rdir = ui.routines / "uir"
    path = rdir / "routine.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg["rules"] = ["ask-policy"]
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/routine/uir")
    unfold(ui_page)
    panel = ui_page.locator("#sec-general-rules + .panel")
    expect(panel.locator(".rulepicker")).to_be_visible()
    row = panel.locator('.avail-row[data-rule="evidence-discipline"]')
    expect(row).to_be_visible()
    row.locator('input[type="checkbox"]').check()
    expect(row).to_have_class(re.compile(r"\bpending\b"))       # staged, marked where it sits
    expect(panel.get_by_role("button", name="apply")).to_have_count(0)   # the page accepts
    ui_page.locator(".accept-bar [data-accept]").click()
    expect(visible_toast(ui_page)).to_contain_text("accepted")
    until(lambda: "evidence-discipline" in yaml.safe_load(
        path.read_text(encoding="utf-8"))["rules"], what="the accepted rule")
    assert not (rdir / "rules").exists()               # one copy only: the library's
    assert "evidence-discipline" not in (rdir / "main.md").read_text(encoding="utf-8")

    ui_page.reload()                                   # the tick survives a fresh settings read
    unfold(ui_page)
    reloaded = ui_page.locator("#sec-general-rules + .panel")
    # a bound rule leaves the catalogue and reads as something the routine practises
    expect(reloaded.locator('.rule-bound[data-rule="evidence-discipline"]')).to_be_visible()
    expect(reloaded.locator('.avail-row[data-rule="evidence-discipline"]')).to_have_count(0)
