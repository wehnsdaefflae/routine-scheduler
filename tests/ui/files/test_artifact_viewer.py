"""The artifact panel shows the file the reader picked, as the file is written."""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from ui_helpers import until

RUN = "20260715-150000"


def _artifacts(ui, files: dict[str, str]) -> None:
    ui.seed_run("uir", RUN, "finished", summary="done")
    art = ui.routine_dir("uir") / "artifacts"
    art.mkdir(exist_ok=True)
    for name, text in files.items():
        (art / name).write_text(text, encoding="utf-8")


def test_the_viewer_shows_the_artifact_picked_last(ui, ui_page):
    """Two clicks put two fetches in flight. The first one landing LAST must not repaint the
    viewer with the file the reader has already moved off."""
    _artifacts(ui, {"slow.md": "# the slow one", "fast.md": "# the fast one"})
    held = []

    def hold(route):        # Playwright wraps a Python function, never a bound builtin
        held.append(route)

    ui_page.route(re.compile(r".*/artifact\?path=artifacts%2Fslow\.md"), hold)
    ui_page.goto(f"{ui.url}/#/run/uir:{RUN}")

    ui_page.locator(".art-item", has_text="slow.md").click()
    until(lambda: held, what="the slow artifact's fetch", page=ui_page)
    ui_page.locator(".art-item", has_text="fast.md").click()
    name = ui_page.locator(".art-viewer-head .art-name")
    expect(name).to_have_text("fast.md")

    for route in held:                     # the superseded responses arrive after all; a list
        route.continue_()                  # refresh may have re-opened slow.md, and one left held
                                           # blocks the page's teardown
    ui_page.wait_for_timeout(600)
    expect(name).to_have_text("fast.md")
    expect(ui_page.locator(".art-viewer .prose")).to_have_text("the fast one")
    expect(ui_page.locator(".art-row.on")).to_contain_text("fast.md")


def test_a_json_artifact_that_does_not_parse_still_shows_its_text(ui, ui_page):
    _artifacts(ui, {"data.json": '{"rows": 3,}'})
    ui_page.goto(f"{ui.url}/#/run/uir:{RUN}")
    ui_page.locator(".art-item", has_text="data.json").click()
    expect(ui_page.locator(".art-viewer pre.art-pre")).to_have_text('{"rows": 3,}')


def test_a_quoted_csv_value_keeps_its_comma(ui, ui_page):
    """A value with the separator in it is quoted by every csv writer; it is ONE cell."""
    _artifacts(ui, {"people.csv": 'name,city\n"Smith, John",Berlin\n"say ""hi""",Paris\n\n'})
    ui_page.goto(f"{ui.url}/#/run/uir:{RUN}")
    ui_page.locator(".art-item", has_text="people.csv").click()
    rows = ui_page.locator(".art-viewer .art-table tr")
    expect(rows).to_have_count(3)                        # the blank last line is not a row
    expect(rows.nth(0).locator("th")).to_have_text(["name", "city"])
    expect(rows.nth(1).locator("td")).to_have_text(["Smith, John", "Berlin"])
    expect(rows.nth(2).locator("td")).to_have_text(['say "hi"', "Paris"])


def test_a_report_written_mid_reply_appears_in_the_conversation_panel(ui, ui_page):
    """The panel lists artifacts/, reports/ AND output/ (R339). A write into any of them,
    seen while the reply works, refreshes it — the hook used to know only artifacts/."""
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.locator(".conv-new textarea").fill("Write me a report.")
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")
    slug = ui_page.url.rsplit("/", 1)[-1]
    run_dir = ui.seed_run(slug, "20260715-120000", "running", home=ui.conversations)
    ui_page.reload()
    panel = ui_page.locator(".art-list")
    expect(panel).to_contain_text("No artifacts yet")

    reports = ui.conversations / slug / "reports"
    reports.mkdir()
    (reports / "findings.md").write_text("# findings", encoding="utf-8")
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "observation", "turn": 1, "payload": {
            "kind": "write_file", "path": "reports/findings.md", "bytes": 10}}) + "\n")

    expect(panel.locator(".art-item", has_text="findings.md")).to_be_visible()


def test_a_rebuilt_list_keeps_the_keyboard_on_its_row(ui, ui_page):
    """The list is redrawn whole — by every refresh, and by opening a row to move the highlight —
    and a removed button took focus with it to the page body. Enter on a row opens it and
    leaves focus on that row, so the next Tab reaches its delete."""
    _artifacts(ui, {"notes.md": "# n"})
    ui_page.goto(f"{ui.url}/#/run/uir:{RUN}")
    ui_page.locator(".art-item").focus()
    ui_page.keyboard.press("Enter")
    expect(ui_page.locator(".art-row.on")).to_contain_text("notes.md")   # rebuilt by the open
    expect(ui_page.locator(".art-item")).to_be_focused()
    ui_page.keyboard.press("Tab")
    expect(ui_page.get_by_role("button", name="delete notes.md")).to_be_focused()


def test_a_live_artifact_opens_in_the_live_renderer(ui, ui_page):
    """A `.live.html` in the panel is the chat's live frame — sandboxed to an opaque origin and
    sized to its content — not the plain html iframe every other page gets."""
    _artifacts(ui, {"chart.live.html": '<p id="out">drawn by the artifact</p>'})
    ui_page.goto(f"{ui.url}/#/run/uir:{RUN}")
    ui_page.locator(".art-item", has_text="chart.live.html").click()
    frame = ui_page.locator(".art-viewer iframe.live-frame")
    expect(frame).to_have_count(1)
    expect(ui_page.locator(".art-viewer iframe.art-frame")).to_have_count(0)
    assert frame.get_attribute("sandbox") == "allow-scripts"

    def drawn():
        return any(f.evaluate("() => document.getElementById('out')?.textContent || ''")
                   == "drawn by the artifact" for f in ui_page.frames if f.parent_frame)

    until(drawn, what="the live artifact's own document", page=ui_page)


def test_a_list_read_that_lands_late_does_not_undo_a_newer_one(ui, ui_page):
    """List reads overlap: a write's refresh and the reader's own. The older answer arriving last
    must not take away the file the newer one brought."""
    _artifacts(ui, {"old.md": "# old"})
    ui_page.goto(f"{ui.url}/#/run/uir:{RUN}")
    expect(ui_page.locator(".art-item", has_text="old.md")).to_be_visible()

    ui_page.evaluate("""async () => {
      const {createArtifacts} = await import('/static/components/files/artifacts.js');
      const box = document.createElement('div'); box.id = 'late'; document.body.append(box);
      const real = window.fetch;
      const answers = [];
      window.fetch = (url, init) => String(url).endsWith('/artifacts')
        ? new Promise((resolve) => answers.push((names) => resolve(new Response(JSON.stringify(
            names.map((name) => ({name, path: `artifacts/${name}`, size: 9, mtime: 1}))),
            {status: 200, headers: {'content-type': 'application/json'}}))))
        : real(url, init);
      const panel = createArtifacts(box, {slug: 'uir', base: 'routines'});
      const newer = panel.refresh();
      while (answers.length < 2) await new Promise((r) => setTimeout(r, 10));
      answers[1](['a.md', 'b.md']);
      await newer;
      answers[0](['a.md']);
      await new Promise((r) => setTimeout(r, 200));
      window.fetch = real;
    }""")
    expect(ui_page.locator("#late .art-item .art-name")).to_have_text(["a.md", "b.md"])


def test_a_panel_torn_down_mid_open_keeps_no_object_url(ui, ui_page):
    """The view's teardown frees the viewer's object URLs, and an open that begins after it — the
    answer to a list read still in flight — holds none either."""
    _artifacts(ui, {"kept.txt": "words"})
    ui_page.goto(f"{ui.url}/#/run/uir:{RUN}")
    expect(ui_page.locator(".art-item", has_text="kept.txt")).to_be_visible()

    held = ui_page.evaluate("""async () => {
      const {createArtifacts} = await import('/static/components/files/artifacts.js');
      const box = document.createElement('div'); document.body.append(box);
      const live = new Set();
      const make = URL.createObjectURL.bind(URL), drop = URL.revokeObjectURL.bind(URL);
      URL.createObjectURL = (b) => { const u = make(b); live.add(u); return u; };
      URL.revokeObjectURL = (u) => { live.delete(u); drop(u); };
      const panel = createArtifacts(box, {slug: 'uir', base: 'routines'});
      await panel.openPath('artifacts/kept.txt');
      while (!box.querySelector('.art-viewer-head')) await new Promise((r) => setTimeout(r, 10));
      const open = live.size;
      const late = panel.refresh();
      panel.destroy();
      await late;
      await new Promise((r) => setTimeout(r, 600));
      URL.createObjectURL = make; URL.revokeObjectURL = drop;
      return [open, live.size];
    }""")
    assert held == [1, 0], held
