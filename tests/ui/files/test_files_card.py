"""The card of the files a run touched offers a click only for what can be opened."""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from ui_helpers import elapse

TS = "20261121-120000"
SLOWEST_RETRY_MS = 15_000


def test_a_row_still_being_checked_gets_no_click_until_its_verdict_lands(ui, ui_page):
    """A slow share's file is not known to be there yet, and a button that then fails is worse than
    a placeholder. The card asks again by itself, and the verdict brings the buttons."""
    run_dir = ui.seed_run("uir", TS, "finished", summary="done")
    kept = ui.routine_dir("uir") / "artifacts" / "kept.md"
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text("kept", encoding="utf-8")
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "observation", "turn": 1, "payload": {
            "kind": "write_file", "path": "artifacts/kept.md", "bytes": 4}}) + "\n")
    checked = False

    def answer(route):           # every read until then, for the page may make more than one
        response = route.fetch()
        body = response.json()
        if not checked:
            body["files"][0]["servable"] = None
            body["pending"] = True
        route.fulfill(response=response, json=body)

    ui_page.route(re.compile(rf"/api/runs/uir:{TS}/files$"), answer)
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/run/uir:{TS}")
    row = ui_page.locator(".file-row").first
    expect(row).to_contain_text("artifacts/kept.md")
    expect(row.locator(".file-act")).to_have_attribute("title", re.compile("network share"))
    expect(row.locator("button.file-act")).to_have_count(0)
    checked = True
    elapse(ui_page, SLOWEST_RETRY_MS)
    expect(row.locator("button.file-act")).to_have_count(2)
