"""An obligation that waits on the operator is a card on the Decisions page."""

from __future__ import annotations

from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.goals import obligations
from ui_helpers import until


def test_an_obligation_waiting_on_the_operator_is_his_card(ui, ui_page):
    routine = ui.routines / "uir"
    atomic_write_json(routine / obligations.FILE, {"open": [
        {"id": "b17", "text": "video 1 is approved", "quote": "approve it", "since": "2026-10-26",
         "from_run": "uir:1", "remains": "do: listen to the new cut at cuts/v2.mp4; why: the client asked for it", "waits": "operator",
         "waits_since": "2026-11-10"}]})
    d = ui.routines / ".control" / "pending-creations"
    d.mkdir(parents=True, exist_ok=True)
    pid = "pc-20261119-090000-cccccc"
    atomic_write_json(d / f"{pid}.json", {
        "id": pid, "kind": "owed-obligation", "routine": "uir", "run_id": "",
        "created_at": "2026-11-19T09:00:00+01:00", "summary": "uir waits on you for b17",
        "fields": {"routine": "uir", "id": "b17", "from_run": "uir:1",
                   "text": "video 1 is approved", "quote": "approve it",
                   "remains": "do: listen to the new cut at cuts/v2.mp4; why: the client asked for it", "since": "2026-10-26",
                   "waits_since": "2026-11-10", "days": 24}})
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator("[data-owed='uir/b17']")
    # the instruction leads, labelled as the operator's to do; the why is its own line, not the lead
    expect(card).to_contain_text("what to do: listen to the new cut at cuts/v2.mp4")
    expect(card).to_contain_text("why: the client asked for it")
    expect(card).not_to_contain_text("what to do: do:")   # the form's `do:` is the label
    card.get_by_role("button", name="it's done").click()
    expect(ui_page.locator("#toast")).to_contain_text("b17 marked done")
    until(lambda: not read_json(routine / obligations.FILE)["open"])
    assert read_json(routine / obligations.FILE)["settled"][0]["how"] == "met"
