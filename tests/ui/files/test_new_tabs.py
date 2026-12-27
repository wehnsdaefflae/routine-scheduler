"""A file opened in a tab of its own, or saved: what can run a script never runs as this console,
and every way to do it is one helper's."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

from artifacts_on_page import EXPORTER, PROBE, RUN, open_run, seed_artifacts, what_it_read
from transcript_page import PNG
from ui_helpers import elapse, open_rail, until


@pytest.mark.parametrize("opened_from", ["the viewer", "the files card"])
def test_a_page_a_run_wrote_runs_sandboxed_in_its_own_tab(ui, ui_page, opened_from):
    """A blob has the console's origin, so opened as one the page would hold the operator's token.
    It runs, in a frame whose origin is its own, and gets nothing."""
    seed_artifacts(ui, {"probe.html": PROBE})
    if opened_from == "the viewer":
        open_run(ui, ui_page)
        ui_page.locator(".art-item", has_text="probe.html").click()
        opener = ui_page.locator(".art-viewer-head a", has_text="open")
    else:
        run_dir = ui.seed_run("uir", RUN, "finished", summary="done")
        with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "observation", "turn": 1, "payload": {
                "kind": "write_file", "path": "artifacts/probe.html", "bytes": 42}}) + "\n")
        open_run(ui, ui_page)
        open_rail(ui_page, "files")
        opener = ui_page.locator(".file-row", has_text="probe.html").locator(
            '.file-act[title="open in a new tab"]')
    with ui_page.expect_popup() as popup:
        opener.click()
    assert what_it_read(popup.value) == "storage:blocked | api:blocked"


def test_a_page_in_its_own_tab_can_save_a_file(ui, ui_page):
    """The wrapping frame is what a reader opened on purpose, so the page inside it may hand work
    back — the one thing it gained; its origin is still its own."""
    seed_artifacts(ui, {"exporter.html": EXPORTER})
    open_run(ui, ui_page)
    ui_page.locator(".art-item", has_text="exporter.html").click()
    with ui_page.expect_popup() as popup:
        ui_page.locator(".art-viewer-head a", has_text="open").click()
    tab = popup.value
    with tab.expect_download() as got:
        tab.frame_locator("iframe").locator("#save").click()
    assert got.value.suggested_filename == "session.txt"


def test_a_passive_file_opens_as_itself(ui, ui_page):
    """The frame is for what can carry a script. Nothing stands between the reader and plain text."""
    seed_artifacts(ui, {"notes.txt": "just words"})
    open_run(ui, ui_page)
    ui_page.locator(".art-item", has_text="notes.txt").click()
    with ui_page.expect_popup() as popup:
        ui_page.locator(".art-viewer-head a", has_text="open").click()
    tab = popup.value
    expect(tab.locator("body")).to_contain_text("just words")
    assert len(tab.frames) == 1, "a text file was wrapped in a frame it does not need"


def test_a_file_is_saved_or_refused_where_it_was_asked_for(ui, ui_page):
    """Saved under its own name. A path outside what the console serves is said beside the control,
    whose own words then come back."""
    ui_page.clock.install()
    seed_artifacts(ui, {"notes.txt": "just words"})
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.wait_for_selector("#view h1")
    call = """async ([run, path, name]) => {
      const {openFile} = await import('/static/components/files/blob-tab.js');
      const said = document.createElement('span');
      said.id = 'said'; said.textContent = '10 B';
      document.querySelector('#said')?.remove();
      document.body.append(said);
      await openFile(`/api/runs/uir:${run}/file?path=${encodeURIComponent(path)}`,
                     name, said, {download: true});
    }"""
    said = ui_page.locator("#said")
    with ui_page.expect_download() as got:
        ui_page.evaluate(call, [RUN, "artifacts/notes.txt", "notes.txt"])
    assert got.value.suggested_filename == "notes.txt"
    expect(said).to_have_text("10 B")

    ui_page.evaluate(call, [RUN, "/etc/passwd", "passwd"])
    expect(said).to_have_text("outside served scope")
    ui_page.clock.run_for(8_000)
    expect(said).to_have_text("10 B")


#: Every object URL the page made and did not free, for as long as the page is loaded.
COUNT_OBJECT_URLS = """() => {
  window.heldUrls = new Set();
  const make = URL.createObjectURL.bind(URL), free = URL.revokeObjectURL.bind(URL);
  URL.createObjectURL = (blob) => { const url = make(blob); window.heldUrls.add(url); return url; };
  URL.revokeObjectURL = (url) => { window.heldUrls.delete(url); free(url); };
}"""


def test_whoever_made_an_object_url_frees_it(ui, ui_page):
    """Each holds its file in memory until the console is closed. The viewer's and a message's
    thumbnail go with their page. One handed to a new tab has no such moment, so it goes when the
    tab has long read it."""
    seed_artifacts(ui, {"probe.html": PROBE})
    shot = ui.routine_dir("uir") / "attachments" / "shot.png"
    shot.parent.mkdir(exist_ok=True)
    shot.write_bytes(PNG)
    run_dir = ui.seed_run("uir", RUN, "finished", summary="done")
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        for event in (
                {"type": "observation", "turn": 1, "payload": {
                    "kind": "write_file", "path": "artifacts/probe.html", "bytes": 42}},
                {"type": "user_injection", "turn": 2, "payload": {
                    "text": "look", "attachments": ["attachments/shot.png"]}}):
            fh.write(json.dumps(event) + "\n")
    ui_page.add_init_script(f"({COUNT_OBJECT_URLS})()")
    ui_page.clock.install()

    def held() -> int:
        return ui_page.evaluate("window.heldUrls.size")

    open_run(ui, ui_page)
    expect(ui_page.locator("img.att-thumb")).to_be_visible()
    thumbnail = held()
    assert thumbnail, "the thumbnail held nothing, so this proves nothing"
    ui_page.locator(".art-item", has_text="probe.html").click()
    until(lambda: held() > thumbnail, what="the viewer's object URL", page=ui_page)
    open_rail(ui_page, "files")
    shown = held()
    with ui_page.expect_popup() as popup:
        ui_page.locator(".file-row", has_text="probe.html").locator(
            '.file-act[title="open in a new tab"]').click()
    what_it_read(popup.value)
    assert held() > shown, "the new tab's file held nothing, so this proves nothing"

    ui_page.evaluate("() => { location.hash = '#/help'; }")
    ui_page.wait_for_selector("#view h1:has-text('Help')")
    elapse(ui_page, 60_000)
    until(lambda: held() == 0, what="every object URL freed",
          page=ui_page)
