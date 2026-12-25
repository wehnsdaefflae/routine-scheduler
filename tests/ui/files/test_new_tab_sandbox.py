"""A file a routine wrote, opened in a NEW TAB, must not run as this console."""

from __future__ import annotations

import json

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

from ui_helpers import TOKEN, open_rail, until

PROBE = ("<!doctype html><title>probe</title><body><p id=out>pending</p><script>"
         "let v; try { v = localStorage.getItem('rsched_token') || 'no token'; }"
         " catch (e) { v = 'blocked'; }"
         "document.getElementById('out').textContent = v;</script>")


def _what_the_page_read(tab) -> list[str]:
    """The probe's verdict from whichever frame of the tab it ran in."""
    found: list[str] = []

    def ran() -> bool:
        found.clear()
        for frame in tab.frames:
            try:
                text = frame.evaluate("() => document.getElementById('out')?.textContent || ''")
            except PlaywrightError:   # a frame mid-navigation has nothing to say yet
                continue
            if text and text != "pending":
                found.append(text)
        return bool(found)

    until(ran, what="the planted page's script", page=tab)
    return found


def test_an_html_artifact_opened_in_a_new_tab_runs_sandboxed(ui, ui_page):
    ui.seed_run("uir", "20260715-150000", "finished", summary="done")
    art = ui.routine_dir("uir") / "artifacts"
    art.mkdir(exist_ok=True)
    (art / "probe.html").write_text(PROBE, encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-150000")
    ui_page.locator(".art-item", has_text="probe.html").click()
    opener = ui_page.locator(".art-viewer-head a", has_text="open")
    expect(opener).to_be_visible()

    with ui_page.expect_popup() as popup:
        opener.click()
    found = _what_the_page_read(popup.value)

    assert TOKEN not in found, "a routine's page read the operator token from a new tab"
    assert found == ["blocked"], found     # it RAN — scripts work, the origin is opaque


def test_a_page_the_run_wrote_opened_from_the_files_card_runs_sandboxed(ui, ui_page):
    run_dir = ui.seed_run("uir", "20260715-140000", "finished", summary="done")
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "observation", "turn": 1, "payload": {
            "kind": "write_file", "path": "artifacts/probe.html", "bytes": 42}}) + "\n")
    art = ui.routine_dir("uir") / "artifacts"
    art.mkdir(exist_ok=True)
    (art / "probe.html").write_text(PROBE, encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-140000")
    open_rail(ui_page, "files")
    row = ui_page.locator(".file-row", has_text="probe.html")
    expect(row).to_be_visible()

    with ui_page.expect_popup() as popup:
        row.locator('.file-act[title="open in a new tab"]').click()
    found = _what_the_page_read(popup.value)

    assert TOKEN not in found, "a page the run wrote read the operator token from a new tab"
    assert found == ["blocked"], found


def test_a_passive_file_still_opens_as_itself(ui, ui_page):
    """The frame is for what can carry script. Plain text opens as itself — no wrapper page
    between the reader and the file."""
    ui.seed_run("uir", "20260715-150000", "finished", summary="done")
    art = ui.routine_dir("uir") / "artifacts"
    art.mkdir(exist_ok=True)
    (art / "notes.txt").write_text("just words", encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-150000")
    ui_page.locator(".art-item", has_text="notes.txt").click()
    opener = ui_page.locator(".art-viewer-head a", has_text="open")
    expect(opener).to_be_visible()

    with ui_page.expect_popup() as popup:
        opener.click()
    tab = popup.value
    tab.wait_for_load_state()
    assert len(tab.frames) == 1, "a text file was wrapped in a frame it does not need"
    expect(tab.locator("body")).to_contain_text("just words")


def test_a_file_is_saved_or_refused_where_it_was_asked_for(ui, ui_page):
    """`openFile` is the console's one way to hand a fetched file over: `download` saves it under
    its own name, and a path outside what the console serves is said beside the control, then the
    control's own words come back."""
    ui.seed_run("uir", "20260715-150000", "finished", summary="done")
    art = ui.routine_dir("uir") / "artifacts"
    art.mkdir(exist_ok=True)
    (art / "notes.txt").write_text("just words", encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    call = """async ([path, name]) => {
      const {openFile} = await import('/static/components/files/blob-tab.js');
      const said = document.createElement('span');
      said.id = 'said'; said.textContent = '10 B';
      document.querySelector('#said')?.remove();
      document.body.append(said);
      await openFile(`/api/runs/uir:20260715-150000/file?path=${encodeURIComponent(path)}`,
                     name, said, {download: true});
    }"""

    with ui_page.expect_download() as got:
        ui_page.evaluate(call, ["artifacts/notes.txt", "notes.txt"])
    assert got.value.suggested_filename == "notes.txt"
    expect(ui_page.locator("#said")).to_have_text("10 B")

    ui_page.evaluate(call, ["/etc/passwd", "passwd"])
    expect(ui_page.locator("#said")).to_have_text("outside served scope")
    expect(ui_page.locator("#said")).to_have_text("10 B", timeout=8000)
