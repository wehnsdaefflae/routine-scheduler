"""The artifact panel shows the file the reader picked, as the file is written."""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import expect

from artifacts_on_page import EXPORTER, PROBE, open_run, seed_artifacts, what_it_read
from ui_helpers import held_requests, round_trip, start_conversation, until


@pytest.mark.parametrize(("name", "frame"), [
    ("exporter.html", "iframe.art-frame"),
    ("exporter.live.html", "iframe.live-frame"),
])
def test_an_artifact_page_can_hand_a_file_back(ui, ui_page, name, frame):
    """An interactive artifact is where a reader's work accumulates, and a frame that cannot save
    loses the session. The click inside the frame makes a blob and saves it, under the name the
    page chose."""
    seed_artifacts(ui, {name: EXPORTER})
    open_run(ui, ui_page)
    ui_page.locator(".art-item", has_text=name).click()
    inside = ui_page.frame_locator(f".art-viewer {frame}")
    with ui_page.expect_download() as got:
        inside.locator("#save").click()
    assert got.value.suggested_filename == "session.txt"
    expect(inside.locator("#out")).to_have_text("saved")


#: What the frame answers about the three ways a page could hand work back other than saving it.
#: The copy runs from a real click, which is the only form the opaque origin has.
WHAT_IT_CAN = """<!doctype html><meta charset="utf-8"><title>reach</title>
<body><textarea id="text">session text</textarea>
<button id="go">go</button><p id="out">pending</p><script>
document.getElementById("go").addEventListener("click", function () {
  var said = [];
  try { localStorage.setItem("k", "v"); said.push("storage:yes"); }
  catch (e) { said.push("storage:throws"); }
  var t = document.getElementById("text");
  t.select();
  said.push("select:" + (t.selectionEnd > t.selectionStart));
  said.push("execCommand:" + document.execCommand("copy"));
  var say = function (word) {
    document.getElementById("out").textContent = said.concat(["clipboard:" + word]).join(" | ");
  };
  if (!navigator.clipboard) return say("absent");
  navigator.clipboard.writeText(t.value).then(function () { say("writes"); },
                                              function () { say("refused"); });
});
</script>"""


def test_what_an_artifact_page_may_reach_at_runtime(ui, ui_page):
    """The guidance in docs/conversations.md tells artifact authors what they may rely on, and this
    is where that list is measured: storage THROWS in the frame's opaque origin, the async clipboard
    is refused there, and a copy works only as the old gesture-backed command."""
    seed_artifacts(ui, {"reach.html": WHAT_IT_CAN})
    open_run(ui, ui_page)
    ui_page.locator(".art-item", has_text="reach.html").click()
    inside = ui_page.frame_locator(".art-viewer iframe.art-frame")
    inside.locator("#go").click()
    expect(inside.locator("#out")).to_have_text(
        "storage:throws | select:true | execCommand:true | clipboard:refused")


def test_saving_is_all_an_artifact_frame_gained(ui, ui_page):
    """Downloads are granted on their own: the frame's origin stays opaque, so the page still
    reaches neither the console's storage nor its API."""
    seed_artifacts(ui, {"probe.html": PROBE})
    open_run(ui, ui_page)
    ui_page.locator(".art-item", has_text="probe.html").click()
    frame = ui_page.locator(".art-viewer iframe.art-frame")
    assert frame.get_attribute("sandbox") == "allow-scripts allow-downloads"
    assert what_it_read(ui_page) == "storage:blocked | api:blocked"


def test_the_viewer_shows_the_artifact_picked_last(ui, ui_page):
    """Two picks put two reads in flight, and the first one landing last must not show the file the
    reader has already left."""
    seed_artifacts(ui, {"slow.md": "# the slow one", "fast.md": "# the fast one"})
    name = ui_page.locator(".art-viewer-head .art-name")
    with held_requests(ui_page, re.compile(r".*/artifact\?path=artifacts%2Fslow\.md")) as held:
        open_run(ui, ui_page)
        ui_page.locator(".art-item", has_text="slow.md").click()
        until(lambda: held, what="the slow artifact's fetch", page=ui_page)
        ui_page.locator(".art-item", has_text="fast.md").click()
        expect(name).to_have_text("fast.md")
    round_trip(ui_page)
    expect(name).to_have_text("fast.md")
    expect(ui_page.locator(".art-viewer .prose")).to_have_text("the fast one")
    expect(ui_page.locator(".art-row.on")).to_contain_text("fast.md")


def test_a_json_artifact_that_does_not_parse_still_shows_its_text(ui, ui_page):
    """A file a run half wrote is the one a person most needs to read."""
    seed_artifacts(ui, {"data.json": '{"rows": 3,}'})
    open_run(ui, ui_page)
    ui_page.locator(".art-item", has_text="data.json").click()
    expect(ui_page.locator(".art-viewer pre.art-pre")).to_have_text('{"rows": 3,}')


def test_a_quoted_csv_value_keeps_its_comma(ui, ui_page):
    """A value with the separator in it is quoted by every csv writer; it is ONE cell."""
    seed_artifacts(ui, {"people.csv": 'name,city\n"Smith, John",Berlin\n"say ""hi""",Paris\n\n'})
    open_run(ui, ui_page)
    ui_page.locator(".art-item", has_text="people.csv").click()
    rows = ui_page.locator(".art-viewer .art-table tr")
    expect(rows).to_have_count(3)                        # the blank last line is not a row
    expect(rows.nth(0).locator("th")).to_have_text(["name", "city"])
    expect(rows.nth(1).locator("td")).to_have_text(["Smith, John", "Berlin"])
    expect(rows.nth(2).locator("td")).to_have_text(['say "hi"', "Paris"])


def test_a_report_written_mid_reply_appears_in_the_conversation_panel(ui, ui_page):
    """The panel lists artifacts/, reports/ and output/, and a write into any of them seen while the
    reply works brings its row."""
    slug, home = start_conversation(ui, ui_page, "Write me a report.")
    run_dir = ui.seed_run(slug, "20260715-120000", "running", home=ui.conversations)
    ui_page.reload()
    panel = ui_page.locator(".art-list")
    expect(panel).to_contain_text("No artifacts yet")

    reports = home / "reports"
    reports.mkdir()
    (reports / "findings.md").write_text("# findings", encoding="utf-8")
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "observation", "turn": 1, "payload": {
            "kind": "write_file", "path": "reports/findings.md", "bytes": 10}}) + "\n")

    expect(panel.locator(".art-item", has_text="findings.md")).to_be_visible()


def test_a_rebuilt_list_keeps_the_keyboard_on_its_row(ui, ui_page):
    """The list is drawn whole again by every refresh and every opening, and a button that is taken
    away takes the focus with it. Enter on a row opens it and leaves focus there, so the next Tab
    reaches its delete, which is a button of its own beside the row's."""
    seed_artifacts(ui, {"notes.md": "# n"})
    open_run(ui, ui_page)
    ui_page.locator(".art-item").focus()
    ui_page.keyboard.press("Enter")
    expect(ui_page.locator(".art-row.on")).to_contain_text("notes.md")   # rebuilt by the open
    expect(ui_page.locator(".art-item")).to_be_focused()
    ui_page.keyboard.press("Tab")
    expect(ui_page.get_by_role("button", name="delete notes.md")).to_be_focused()
    ui_page.keyboard.press("Enter")
    expect(ui_page.get_by_role("dialog", name=re.compile(r"Delete artifact notes\.md"))
           ).to_be_visible()


def test_a_live_artifact_opens_in_the_live_renderer(ui, ui_page):
    """A `.live.html` in the panel is the chat's live frame — sandboxed to an opaque origin and
    sized to its content — not the plain html iframe every other page gets."""
    seed_artifacts(ui, {"chart.live.html": '<p id="out">drawn by the artifact</p>'})
    open_run(ui, ui_page)
    ui_page.locator(".art-item", has_text="chart.live.html").click()
    frame = ui_page.locator(".art-viewer iframe.live-frame")
    expect(frame).to_have_count(1)
    expect(ui_page.locator(".art-viewer iframe.art-frame")).to_have_count(0)
    assert frame.get_attribute("sandbox") == "allow-scripts allow-downloads"

    def drawn():
        return any(f.evaluate("() => document.getElementById('out')?.textContent || ''")
                   == "drawn by the artifact" for f in ui_page.frames if f.parent_frame)

    until(drawn, what="the live artifact's own document", page=ui_page)


def test_a_list_read_that_lands_late_does_not_undo_a_newer_one(ui, ui_page):
    """List reads overlap: a write's refresh and the reader's own. The older answer arriving last
    must not take away the file the newer one brought."""
    seed_artifacts(ui, {"old.md": "# old"})
    open_run(ui, ui_page)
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
      window.fetch = real;
      await fetch('/static/lib/latest.js').then((r) => r.text());
    }""")
    expect(ui_page.locator("#late .art-item .art-name")).to_have_text(["a.md", "b.md"])


def test_a_panel_torn_down_mid_open_keeps_no_object_url(ui, ui_page):
    """The view's teardown frees the viewer's object URLs, and an open that begins after it — the
    answer to a list read still in flight — holds none either."""
    seed_artifacts(ui, {"kept.txt": "words"})
    open_run(ui, ui_page)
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
