"""What a rendered artifact's page can DO at runtime — a blob export lands a file (D352)."""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

from .helpers import until

RUN = "20260715-150000"

#: The export idiom every page uses: build a blob, click an <a download>.
EXPORTER = (
    "<!doctype html><title>exporter</title><body>"
    "<button id=go>export drafts</button><script>\n"
    "document.getElementById('go').addEventListener('click', function () {\n"
    "  var a = document.createElement('a');\n"
    "  a.href = URL.createObjectURL(new Blob(['31 reply drafts'], { type: 'text/plain' }));\n"
    "  a.download = 'drafts.txt';\n"
    "  document.body.appendChild(a);\n"
    "  a.click();\n"
    "});\n"
    "</script>")

#: Probes what the frame's opaque origin can reach, and reports into its own DOM. The copy
#: button is the gesture path: `document.execCommand('copy')` needs a user activation, which
#: the test supplies by clicking it.
PROBE = (
    "<!doctype html><title>probe</title><body><pre id=out></pre>"
    "<textarea id=payload>the export payload</textarea>"
    "<button id=copy>copy</button><script>\n"
    "document.getElementById('copy').addEventListener('click', function () {\n"
    "  document.getElementById('payload').select();\n"
    "  var ok;\n"
    "  try { ok = document.execCommand('copy'); } catch (e) { ok = 'threw'; }\n"
    "  document.getElementById('out').textContent += '; execCopy: ' + ok;\n"
    "});\n"
    "var lines = [];\n"
    "try { localStorage.getItem('x'); lines.push('storage: reachable'); }\n"
    "catch (e) { lines.push('storage: blocked'); }\n"
    "var settle = function (name, p) {\n"
    "  return p.then(function (v) { lines.push(name + ': ' + v); },\n"
    "                function (e) { lines.push(name + ': refused'); });\n"
    "};\n"
    "var clip = navigator.clipboard && navigator.clipboard.writeText\n"
    "  ? settle('clipboard', navigator.clipboard.writeText('x')"
    ".then(function () { return 'wrote'; }))\n"
    "  : (lines.push('clipboard: no api'), Promise.resolve());\n"
    "var api;\n"
    "try { api = settle('api', fetch('/api/routines')"
    ".then(function (r) { return r.status; })); }\n"
    "catch (e) { lines.push('api: refused'); api = Promise.resolve(); }\n"
    "Promise.all([clip, api]).then(function () {\n"
    "  document.getElementById('out').textContent = lines.join('; ');\n"
    "});\n"
    "</script>")


def _artifacts(ui, files: dict[str, str]) -> None:
    ui.seed_run("uir", RUN, "finished", summary="done")
    art = ui.routine_dir("uir") / "artifacts"
    art.mkdir(exist_ok=True)
    for name, text in files.items():
        (art / name).write_text(text, encoding="utf-8")


def test_a_blob_export_clicked_inside_an_artifact_lands_a_file(ui, ui_page):
    """An artifact's export button builds a blob and clicks an `<a download>` — the ordinary
    idiom. In a frame sandboxed without `allow-downloads` that click is a SILENT no-op: no
    error, no event, nothing to await, so an export can report success while no file lands.
    The panel's sandbox carries `allow-downloads` (and still no `allow-same-origin`), and the
    proof is a real download whose bytes are the blob's."""
    _artifacts(ui, {"export.html": EXPORTER})
    ui_page.goto(f"{ui.url}/#/run/uir:{RUN}")
    ui_page.locator(".art-item", has_text="export.html").click()
    expect(ui_page.locator(".art-viewer iframe.art-frame")).to_be_visible()

    with ui_page.expect_download() as caught:
        ui_page.frame_locator(".art-viewer iframe.art-frame").get_by_role(
            "button", name="export drafts").click()
    download = caught.value
    assert download.suggested_filename == "drafts.txt"
    landed = Path(download.path())
    assert landed.read_text(encoding="utf-8") == "31 reply drafts"


def test_what_an_artifact_page_may_reach_at_runtime(ui, ui_page):
    """The runtime contract the authoring docs state is MEASURED here, not guessed: the frame's
    opaque origin has no localStorage (reading it throws), cannot write the clipboard
    unprompted, and gets no answer from the console's API — while its own script runs and a
    download (above) is allowed."""
    _artifacts(ui, {"probe.html": PROBE})
    ui_page.goto(f"{ui.url}/#/run/uir:{RUN}")
    ui_page.locator(".art-item", has_text="probe.html").click()
    found: list[str] = []

    def reported() -> bool:
        found.clear()
        for frame in ui_page.frames:
            if frame is ui_page.main_frame:
                continue
            try:
                text = frame.evaluate("() => document.getElementById('out')?.textContent || ''")
            except PlaywrightError:    # a frame mid-navigation has nothing to say yet
                continue
            if text:
                found.append(text)
        return bool(found)

    until(reported, what="the probe artifact's verdict", page=ui_page)
    verdict = found[0]
    assert "storage: blocked" in verdict, verdict
    assert "clipboard: wrote" not in verdict, verdict
    assert "api: 200" not in verdict, verdict
