"""A question on the page of the run that asked it: the pinned form, its option buttons, the
approval strip in the transcript, and an answer given somewhere else first."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from ui_helpers import (
    until,
    visible_toast,
)


def test_a_live_question_is_answered_on_the_runs_page(ui, ui_page):
    """A live run's question is answered on its page: the note says where it goes when time runs
    out, asking back sends an intermediate reply, and an option's click submits it."""
    ui.seed_run("uir", "20260715-100000", "waiting_user",
                question={"qid": "q-rv", "question": "Which path?", "options": ["a", "b"],
                          "default": "a", "expires": "2026-07-15T13:00:00+00:00",
                          "asked": "20260715-100000"})
    ui.seed_question("uir", "q-rv", "Which path?", mode="blocking", default="a")
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-100000")
    box = ui_page.locator(".panel.warn", has_text="Which path?")
    expect(box).to_contain_text("also answerable on the Decisions page")
    expect(box).to_contain_text("without an answer: a")
    box.locator("textarea").fill("thinking out loud: why not both?")
    box.get_by_role("button", name="ask back").click()
    expect(visible_toast(ui_page)).to_contain_text("the model will reply and re-ask")
    answer = json.loads(
        (ui.routine_dir("uir") / "inbox" / "answer-q-rv.json").read_text(encoding="utf-8"))
    assert answer["intermediate"] is True
    assert answer["text"] == "thinking out loud: why not both?"


def test_answering_an_already_resolved_question_settles_gently(ui, ui_page):
    """A question settled elsewhere leaves a stale card here. Its answer meets the server's `no
    open question`, which settles the card with a plain notice: an error toast and re-enabled
    buttons would invite a retry that cannot work (F259)."""
    import re

    ui.seed_run("uir", "20260716-100000", "waiting_user",
                question={"qid": "q-stale", "question": "Which path?", "options": ["a", "b"],
                          "default": "a", "asked": "20260716-100000"})
    ui.seed_question("uir", "q-stale", "Which path?", mode="blocking", default="a")

    def handle(route):
        route.fulfill(status=404, content_type="application/json",
                      body=json.dumps({"detail": "no open question 'q-stale'"}))
    ui_page.route("**/api/questions/q-stale/answer", handle)

    ui_page.goto(f"{ui.url}/#/run/uir:20260716-100000")
    box = ui_page.locator(".panel.warn", has_text="Which path?")
    box.get_by_role("button", name="a", exact=True).click()   # one-click option submit
    # the benign notice appears and it is NOT an error toast
    toast = visible_toast(ui_page)
    expect(toast).to_contain_text("already answered elsewhere")
    expect(toast).not_to_have_class(re.compile(r"\berr\b"))
    # the card settled (the host cleared it) — the actionable option button is gone
    expect(box.get_by_role("button", name="a", exact=True)).to_have_count(0)


def test_run_page_blocking_question_shows_option_buttons(ui, ui_page):
    """The options of a blocking question are buttons on the run page, and one click submits one."""
    ui.seed_run("uir", "20260715-091000", "waiting_user",
                question={"qid": "q-opt", "question": "Pick a lane?",
                          "options": ["fast", "careful"], "default": "careful",
                          "asked": "20260715-091000"})
    ui.seed_question("uir", "q-opt", "Pick a lane?", mode="blocking",
                     options=["fast", "careful"], default="careful")
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-091000")
    panel = ui_page.locator(".panel.warn", has_text="Pick a lane?")
    expect(panel.locator(".answer-opts button")).to_have_count(2)
    panel.get_by_role("button", name="fast", exact=True).click()
    expect(visible_toast(ui_page)).to_contain_text("answer sent")
    until((ui.routine_dir("uir") / "inbox" / "answer-q-opt.json").exists)
    answer = json.loads((ui.routine_dir("uir") / "inbox" / "answer-q-opt.json")
                        .read_text(encoding="utf-8"))
    assert answer["text"] == "fast"


def test_run_transcript_inline_blocking_approval_strip(ui, ui_page):
    """A blocking approval can be given where it is read, in the transcript, through the same
    endpoint; the strip has buttons only, and the one full form stays in the pinned panel (R132).
    """
    run_dir = ui.seed_run("uir", "20260805-090000", "waiting_user",
                          question={"qid": "q-wu", "mode": "blocking",
                                    "question": "Approve revise of global util 'x'?",
                                    "options": ["approve", "decline"],
                                    "type": "util-approval",
                                    "default": "the util is NOT applied until approved",
                                    "asked": "20260805-090000"})
    ui.seed_question("uir", "q-wu", "Approve revise of global util 'x'?", mode="blocking",
                     options=["approve", "decline"],
                     default="the util is NOT applied until approved")
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "question", "payload": {
            "qid": "q-wu", "mode": "blocking",
            "question": "Approve revise of global util 'x'?",
            "options": ["approve", "decline"], "type": "util-approval",
            "default": "the util is NOT applied until approved"}}) + "\n")

    ui_page.goto(f"{ui.url}/#/run/uir:20260805-090000")
    inline = ui_page.locator(".transcript .ev.question")
    expect(inline).to_be_visible()
    expect(inline).to_contain_text("Approve revise of global util 'x'?")
    # buttons only — the free-text row stays with the pinned panel
    expect(inline.locator(".answer-opts button")).to_have_count(2)
    assert inline.locator("textarea").count() == 0
    inline.get_by_role("button", name="approve", exact=True).click()
    until((ui.routine_dir("uir") / "inbox" / "answer-q-wu.json").exists)
    answer = json.loads((ui.routine_dir("uir") / "inbox" / "answer-q-wu.json")
                        .read_text(encoding="utf-8"))
    assert answer["text"] == "approve"
    # settled note: onSuccess writes "✅ answered: approve"; the question_answered bus
    # event may land first with its own phrasing — both start "✅ answered"
    expect(inline).to_contain_text("✅ answered")
