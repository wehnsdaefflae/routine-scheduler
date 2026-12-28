"""How the routine page is laid out: its tabs, its named setting groups, its run table and the prose
on it."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import unfold


def test_activity_and_settings_tabs(ui, ui_page):
    """The page opens on ACTIVITY — what to tell the next run, its runs, its messages — and keeps
    everything the routine IS on the Settings tab, one click away and deep-linkable; the rail's
    "On this page" index lists the Settings sections, and shows only with that tab."""
    ui_page.set_viewport_size({"width": 1425, "height": 950})
    ui_page.goto(f"{ui.url}#/routine/uir")
    expect(ui_page.locator('textarea[data-persist="nextrun-msg-uir"]')).to_be_visible()
    expect(ui_page.locator(".rgroup").first).to_be_hidden()
    expect(ui_page.locator(".side-toc")).to_be_hidden()
    ui_page.get_by_role("tab", name=re.compile("^Settings")).click()
    expect(ui_page.locator(".rgroup").first).to_be_visible()
    expect(ui_page.locator(".side-toc")).to_contain_text("Budgets")
    assert ui_page.url.endswith("?tab=settings")
    # every config section is the shared settingsSection primitive (heading, panel, description)
    unfold(ui_page)
    budgets = ui_page.locator("h2:has-text('Budgets')").locator(
        "xpath=following-sibling::div[contains(@class,'panel')][1]")
    expect(budgets.locator(".muted.small").first).to_contain_text("per-run ceilings")

    ui_page.reload()
    expect(ui_page.locator(".rgroup").first).to_be_visible()   # the tab survives a reload


def test_description_editor_is_multiline(ui, ui_page):
    """A routine's description takes more than one line, so its editor is a text area."""
    ui_page.goto(f"{ui.url}#/routine/uir")
    unfold(ui_page)
    ui_page.wait_for_selector("h2:has-text('Description')")
    section = ui_page.locator("h2:has-text('Description')").locator(
        "xpath=following-sibling::div[contains(@class,'panel')][1]")
    ta = section.locator("textarea")
    expect(ta).to_be_visible()
    # the old single-line text input is gone
    assert section.locator("input[type='text']").count() == 0
    # and the field genuinely holds more than one line
    ta.fill("line one\nline two")
    assert "\n" in ta.input_value()


def test_runs_table_caps_at_ten_with_show_all(ui, ui_page):
    """The run list shows the newest ten and unfolds to the rest, or a long history pushes every
    section below it off the screen (F345)."""
    for i in range(12):
        ui.seed_run("uir", f"202607{i + 1:02d}-000000", "finished", summary=f"run {i}")
    ui_page.goto(f"{ui.url}#/routine/uir")
    rows = ui_page.locator(".runs-box tbody tr")
    expect(rows).to_have_count(10)                       # capped, however many exist
    btn = ui_page.locator(".runs-box button", has_text="show all")
    expect(btn).to_be_visible()
    btn.click()
    expect(ui_page.locator(".runs-box button", has_text="show fewer")).to_be_visible()
    assert rows.count() >= 12, "expanding must render the full history"


def test_every_settings_section_sits_in_a_named_group(ui, ui_page):
    """Every section the settings emit belongs to one of the seven groups — a heading outside
    them is a control nobody looks for. The rarely needed ones sit in a group's "more" menu,
    which is still inside the group."""
    ui_page.goto(f"{ui.url}#/routine/uir?tab=settings")
    ui_page.wait_for_selector(".rgroup")
    titles = ui_page.locator(".rgroup-title").all_inner_texts()
    assert [t.strip().lower() for t in titles] == [
        "schedule & gate", "goal", "abilities", "where it runs", "secrets & access",
        "limits & reach", "models", "identity & recipe"]
    stray = ui_page.evaluate("""() => [...document.querySelectorAll('h2[id^="sec-"]')]
      .filter((h) => h.id !== 'sec-settings' && !h.closest('.rgroup')).map((h) => h.id)""")
    assert stray == [], f"sections outside every group: {stray}"
    for heading in ("Run gate", "Permissions & capabilities", "General rules",
                    "Shared reminders", "Effective surface", "Finish line",
                    "What a finished run delivers", "Budgets", "Own secrets", "Models",
                    "Machines", "Recipe", "State & memory", "Origin"):
        expect(ui_page.locator(".rgroup-body h2", has_text=heading).first).to_have_count(1)


def test_output_compression_is_not_a_setting(ui, ui_page):
    """Lossless output compression is engine behaviour, not a per-routine decision — the page
    offers no control for it."""
    ui_page.goto(f"{ui.url}#/routine/uir")
    unfold(ui_page)
    ui_page.wait_for_selector("#sec-models")
    expect(ui_page.get_by_label("Output compression", exact=True)).to_have_count(0)


def test_a_run_summary_is_rendered_prose_not_raw_markdown(ui, ui_page):
    """The summary column is the one thing a reader scans to decide which run to open, and it
    is MODEL PROSE. Rendered raw it was prefixed with punctuation noise on most rows, and a
    summary whose first line is a heading ran into the line under it."""
    ui.seed_run("uir", "20260715-090000", "finished",
                summary="## **Two applications** went out\nand one came back.")
    ui_page.goto(f"{ui.url}#/routine/uir")
    cell = ui_page.locator(".runs-box tbody tr td.prose").first
    expect(cell).to_be_visible()
    # the heading marker is gone, the bold is BOLD, and the second line stays out of a
    # one-line cell instead of running into the first
    expect(cell).to_have_text("Two applications went out")
    expect(cell.locator("strong")).to_have_text("Two applications")


def test_every_explanation_on_the_page_shares_one_measure(ui, ui_page):
    """A section's description and a panel's intro are ONE voice. They were two: a 68ch-capped
    `p.set-desc` in header mode and an uncapped div in panel mode, so the same copy ran to
    1 350px in one place and 450px in the other on one screen."""
    ui_page.set_viewport_size({"width": 1425, "height": 950})
    ui_page.goto(f"{ui.url}#/routine/uir")
    unfold(ui_page)
    ui_page.wait_for_selector("h2:has-text('Budgets')")
    widths = ui_page.locator(".set-desc").evaluate_all(
        "els => els.map(e => e.getBoundingClientRect().width)")
    assert widths, "the page renders no section descriptions at all"
    assert max(widths) < 640, f"an explanation runs to {max(widths):.0f}px"
