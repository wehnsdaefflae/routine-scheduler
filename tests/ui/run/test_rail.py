"""The run rail's sections: the files a run touched and which of them open, its artifacts, and that
each section folds."""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from ui_helpers import (
    confirm_modal,
)


def test_run_rail_lists_file_activity(ui, ui_page):
    """The run rail's files card answers 'what did this run read and write' at a glance —
    per-path counts from the transcript's observations, failed touches flagged."""
    run_dir = ui.seed_run("uir", "20260715-140000", "finished", summary="done")
    events = [
        {"type": "observation", "turn": 1, "payload": {
            "kind": "read_file", "path": "state/notes.md", "content": "x"}},
        {"type": "observation", "turn": 2, "payload": {
            "kind": "read_file", "path": "state/notes.md", "content": "x"}},
        {"type": "observation", "turn": 3, "payload": {
            "kind": "write_file", "path": "artifacts/report.html", "bytes": 42}},
        {"type": "observation", "turn": 4, "payload": {
            "kind": "edit_file", "path": "routine.yaml", "error": "never writable"}},
    ]
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.writelines(json.dumps(e) + "\n" for e in events)
    (run_dir / "history").mkdir()
    (run_dir / "history" / "notes-001.md").write_text("archived text", encoding="utf-8")
    # the two rows asserted to carry buttons must be real files on disk: the card
    # offers a click only where the route would actually open one
    rdir = ui.routine_dir("uir")
    (rdir / "state").mkdir(parents=True, exist_ok=True)
    (rdir / "state" / "notes.md").write_text("x", encoding="utf-8")
    (rdir / "artifacts").mkdir(parents=True, exist_ok=True)
    (rdir / "artifacts" / "report.html").write_text("<p>hi</p>", encoding="utf-8")

    ui_page.goto(f"{ui.url}/#/run/uir:20260715-140000")
    rows = ui_page.locator(".file-row")
    expect(rows).to_have_count(4)   # 3 touched files + 1 compacted-history row
    expect(rows.nth(0)).to_contain_text("state/notes.md")
    expect(rows.nth(0).locator(".file-ops")).to_have_text("read ×2")
    expect(rows.nth(1).locator(".file-ops")).to_have_text("wrote")
    expect(rows.nth(2)).to_have_class(re.compile(r"\bfile-row err\b"))
    expect(rows.nth(2).locator(".file-ops")).to_have_text("✕1")
    # every servable row carries view + download affordances, and the
    # compaction archive is listed as servable rows under its own sub-head
    expect(rows.nth(0).locator(".file-act")).to_have_count(2)
    expect(rows.nth(1).locator(".file-act")).to_have_count(2)
    expect(ui_page.locator(".filelist .rail-sub")).to_have_text("compacted history")
    hist = ui_page.locator(".file-row.hist")
    expect(hist).to_have_count(1)
    expect(hist).to_contain_text("notes-001.md")
    expect(hist.locator(".file-act")).to_have_count(2)


def test_the_files_card_offers_no_click_for_a_file_it_cannot_serve(ui, ui_page):
    """A run touches files outside what the console serves, and the server refuses those: their row
    has no button and says why, since a click could only fail (D172)."""
    run_dir = ui.seed_run("uir", "20260716-101500", "finished", summary="done")
    rdir = ui.routine_dir("uir")
    (rdir / "artifacts").mkdir(parents=True, exist_ok=True)
    (rdir / "artifacts" / "kept.md").write_text("servable", encoding="utf-8")
    events = [
        {"type": "observation", "turn": 1, "payload": {
            "kind": "write_file", "path": "artifacts/kept.md", "bytes": 8}},
        {"type": "observation", "turn": 2, "payload": {
            "kind": "read_file", "path": "/etc/hostname", "content": "x"}},
    ]
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.writelines(json.dumps(e) + "\n" for e in events)

    ui_page.goto(f"{ui.url}/#/run/uir:20260716-101500")
    rows = ui_page.locator(".file-row")
    expect(rows).to_have_count(2)
    # the file inside the routine dir: both affordances
    servable = rows.nth(0)
    expect(servable).to_contain_text("artifacts/kept.md")
    expect(servable.locator("button.file-act")).to_have_count(2)
    # the path outside every served tree: listed, explained, NOT clickable
    unservable = rows.nth(1)
    expect(unservable).to_contain_text("/etc/hostname")
    expect(unservable).to_have_class(re.compile(r"\bunservable\b"))
    expect(unservable.locator("button.file-act")).to_have_count(0)
    expect(unservable).to_have_attribute("title", re.compile("not served"))


def test_artifact_row_shows_time_and_deletes(ui, ui_page):
    """An artifact is rewritten in place, so its row shows when it last was, in view and not in a
    tooltip; its delete asks first and then removes the file."""
    ui.seed_run("uir", "20260715-150000", "finished", summary="done")
    art = ui.routine_dir("uir") / "artifacts"
    art.mkdir(exist_ok=True)
    (art / "notes.md").write_text("# n", encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-150000")
    row = ui_page.locator(".art-row")
    expect(row).to_have_count(1)
    expect(row.locator(".art-time")).not_to_be_empty()
    row.hover()
    row.locator(".art-del").click()
    # components/ui/dialog.js, not window.confirm: no native dialog handler is installed here, so
    # a call site falling back to confirm() would block the page and fail this test.
    confirm_modal(ui_page, "delete")
    expect(ui_page.locator(".art-item")).to_have_count(0)
    assert not (art / "notes.md").exists()


def test_run_rail_sections_collapse_and_list_a_reports_deliverable(ui, ui_page):
    """The run page's rail is the shared component: its sections fold, and a file under `reports/`
    counts as an artifact."""
    ui.seed_run("uir", "20260715-160000", "finished", summary="done")
    reports = ui.routine_dir("uir") / "reports"
    reports.mkdir(exist_ok=True)
    (reports / "findings.md").write_text("# findings", encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-160000")

    # the file under reports/ IS the artifact
    row = ui_page.locator(".art-item", has_text="findings.md")
    expect(row).to_be_visible()

    # the caps are toggles here, exactly as in the conversation rail; a section a
    # reader rarely needs (children) arrives folded
    cap = ui_page.locator('.run-rail .rail-cap[data-rail="children"]')
    body = cap.locator("xpath=following-sibling::div[1]")
    expect(cap).to_have_class(re.compile(r"closed"))
    expect(body).to_be_hidden()
    cap.click()
    expect(body).to_be_visible()
    cap.click()
    expect(cap).to_have_class(re.compile(r"closed"))
    expect(body).to_be_hidden()
