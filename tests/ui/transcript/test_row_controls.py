"""What a transcript row offers: a copy of what it says, and a report of it to the routine it
belongs to."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from conversation_page import HEADER, phone_page, seed_transcript
from transcript_page import action, mount, observation

TS = "20261112-090000"
RUN = f"uir:{TS}"

ROW = [action(1, {"name": "fs-ops", "args": ["mv", "a", "b"],
                  "say": "moving the file into place"}),
       observation(1, {"kind": "util", "name": "fs-ops", "exit": 0, "stdout": "moved a -> b"})]

def _open(ui, page):
    """The run's own page, and the row on it."""
    seed_transcript(ui.routine_dir("uir"), [HEADER, *ROW], ts=TS)
    page.goto(f"{ui.url}/#/run/{RUN}")
    row = page.locator('.turn[data-turn="1"]')
    expect(row).to_be_visible()
    return row


def test_the_copy_button_copies_what_the_row_says(ui, ui_page):
    """The text a person pastes into a report: the row's address, its narration, its action and the
    result it got, and not the marks of the controls beside them."""
    ui_page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    row = _open(ui, ui_page)
    row.hover()
    row.locator("> .row-copy").click()
    expect(row.locator("> .row-copy")).not_to_have_text("⧉")        # it says that it copied
    got = ui_page.evaluate("navigator.clipboard.readText()")
    for said in (f"run {RUN}, turn 1 (util fs-ops)", "moving the file into place", "moved a -> b"):
        assert said in got, got
    assert "⧉" not in got and "🐞" not in got, got


def test_a_row_is_reported_to_the_routine_it_belongs_to(ui, ui_page):
    """The dialog names where the report goes and opens with the row's address and words, to be
    edited. Queued, it is one message in the routine's inbox and one row of the report ledger in the
    operator's name, whose number the person is told."""
    row = _open(ui, ui_page)
    row.hover()
    bug = row.locator("> .row-bug")
    expect(bug).to_have_attribute(
        "title", "report this row as a bug — a report to uir, pre-filled and editable")
    bug.click()
    dialog = ui_page.locator(".modal-overlay")
    expect(dialog).to_contain_text("uir")
    box = dialog.locator(".bug-box")
    drafted = box.input_value()
    assert f"run {RUN}, turn 1 (util fs-ops)" in drafted
    assert "moving the file into place" in drafted
    added = "the destination was overwritten without a warning"
    box.fill(drafted + added)
    dialog.get_by_role("button", name="queue it").click()
    expect(dialog).to_have_count(0)
    [message] = (ui.routine_dir("uir") / "inbox").glob("msg-*.json")
    text = json.loads(message.read_text(encoding="utf-8"))["text"]
    assert added in text and RUN in text and "turn 1" in text
    ledger = (ui.routines / ".control" / "reports.jsonl").read_text(encoding="utf-8")
    [report] = [r for r in map(json.loads, ledger.splitlines())
                if r.get("target") == "uir" and "event" not in r]
    assert (report["routine"], report["run_id"]) == ("operator", "console")
    assert report["id"].startswith("R") and added in report["detail"]
    expect(ui_page.locator("#toast")).to_contain_text(report["id"])


def test_a_row_of_no_routine_is_copied_but_not_reported(ui, ui_page):
    """Without an owner there is no inbox to reach, so the control is absent and not broken. A
    transcript that knows its routine and not its run names the row by the routine."""
    lone = mount(ui, ui_page, ROW, box="lone")
    expect(lone.locator(".row-copy")).to_have_count(1)
    expect(lone.locator(".row-bug")).to_have_count(0)
    owned = mount(ui, ui_page, ROW, box="owned", slug="uir")
    owned.locator(".turn").hover()
    owned.locator(".row-bug").click()
    assert "routine uir, turn 1 (util fs-ops)" in ui_page.locator(".bug-box").input_value()


def test_the_controls_wait_for_a_pointer_only_where_there_is_one(ui, ui_page):
    """Quiet for a mouse until the row is under it. A touch screen has no hover, and a control
    nobody can see would still take the tap, so there they always show."""
    row = _open(ui, ui_page)
    for name, glyph in ((".row-copy", "⧉"), (".row-bug", "🐞")):
        expect(row.locator(f"> {name}")).to_have_css("opacity", "0")
        expect(row.locator(f"> {name}")).to_have_text(glyph)
    row.hover()
    for name in (".row-copy", ".row-bug"):
        expect(row.locator(f"> {name}")).not_to_have_css("opacity", "0")
    with phone_page(ui, ui_page.context.browser) as phone:
        row = _open(ui, phone)
        for name in (".row-copy", ".row-bug"):
            expect(row.locator(f"> {name}")).not_to_have_css("opacity", "0")
