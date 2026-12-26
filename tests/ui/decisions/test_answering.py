"""Answering on the Decisions page, seen on the page and in the file the asking run reads: an
option, typed text, a snooze, a deferral; and what the page keeps for a reader who is typing
while it redraws."""

from __future__ import annotations

import json

import yaml
from playwright.sync_api import expect

from ui_helpers import (
    held_requests,
    until,
    visible_toast,
)


def test_decisions_answer_flow(ui, ui_page):
    ui.seed_question("uir", "q-color", "Which color should the report use?",
                     options=["red", "blue"], default="red")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    expect(card).to_be_visible()
    expect(card).to_contain_text("Which color should the report use?")
    expect(card).to_contain_text("without an answer: red")

    # clicking an option button SUBMITS that option one-click (free-text answering
    # stays possible — covered by the blocking-question flow below)
    card.get_by_role("button", name="1 · red").click()
    expect(visible_toast(ui_page)).to_contain_text("answered")
    expect(card).to_contain_text("answered, queued")
    answer = json.loads(
        (ui.routine_dir("uir") / "inbox" / "answer-q-color.json").read_text(encoding="utf-8"))
    assert answer["text"] == "red"
    assert answer["source"] == "web"


def test_decisions_blocking_question_from_live_run(ui, ui_page):
    ui.seed_run("uir", "20260715-090000", "waiting_user",
                question={"qid": "q-go", "question": "Ship it?", "options": [],
                          "default": "", "asked": "20260715-090000"})
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item.warn")   # blocking questions render loud
    expect(card).to_contain_text("Ship it?")
    card.locator('textarea[data-persist="answer-q-go"]').fill("yes — ship")
    card.get_by_role("button", name="answer").click()
    expect(visible_toast(ui_page)).to_contain_text("answered — the run resumes")
    answer = json.loads(
        (ui.routine_dir("uir") / "inbox" / "answer-q-go.json").read_text(encoding="utf-8"))
    assert answer["text"] == "yes — ship"


def test_decisions_snooze_and_defer(ui, ui_page):
    ui.seed_question("uir", "q-snz", "Review the weekly digest?")
    ui.seed_run("uir", "20260715-090000", "waiting_user",
                question={"qid": "q-blk", "question": "Overwrite the export?", "options": [],
                          "default": "keep both", "asked": "20260715-090000"})
    ui.seed_question("uir", "q-blk", "Overwrite the export?", mode="blocking",
                     default="keep both")
    ui_page.goto(f"{ui.url}/#/questions")

    # snooze the deferred one → it leaves the inbox and waits under the Snoozed filter
    card = ui_page.locator(".question-item", has_text="weekly digest")
    card.locator("select").select_option("60")
    expect(visible_toast(ui_page)).to_contain_text("snoozed")
    expect(ui_page.locator(".question-item", has_text="weekly digest")).to_have_count(0)
    record = json.loads((ui.routine_dir("uir") / "questions" / "pending" / "q-snz.json")
                        .read_text(encoding="utf-8"))
    assert record["snoozed_until"]
    ui_page.get_by_label("Filter and sort decisions").click()   # the filters ride the menu
    ui_page.get_by_role("button", name="Snoozed 1").click()
    snoozed = ui_page.locator(".question-item", has_text="weekly digest")
    expect(snoozed.locator(".q-meta", has_text="snoozed")).to_be_visible()
    snoozed.get_by_role("button", name="unsnooze").click()
    expect(visible_toast(ui_page)).to_contain_text("back in the inbox")

    # defer the blocking one → the release marker lands in the inbox, the card settles
    ui_page.get_by_label("Filter and sort decisions").click()
    ui_page.get_by_role("button", name="All 2").click()
    blocking = ui_page.locator(".question-item", has_text="Overwrite the export?")
    blocking.get_by_role("button", name="defer to next run").click()
    expect(visible_toast(ui_page)).to_contain_text("deferred")
    marker = json.loads((ui.routine_dir("uir") / "inbox" / "answer-q-blk.json")
                        .read_text(encoding="utf-8"))
    assert marker["defer"] is True


def test_decisions_inbox_groups(ui, ui_page):
    """The page groups its cards by urgency, blocking before closing; a blocking one about to
    expire wears a loud chip, and the keyboard starts on the most urgent."""
    from datetime import UTC, datetime, timedelta

    soon = (datetime.now(UTC) + timedelta(minutes=10)).isoformat(timespec="seconds")
    ui.seed_question("uir", "q-d1", "Deferred thing?", asked="20260715-090000")
    ui.seed_run("uir", "20260715-090000", "waiting_user",
                question={"qid": "q-b1", "question": "Blocking thing?", "options": [],
                          "asked": "20260715-090000", "expires": soon})
    ui.seed_question("uir", "q-b1", "Blocking thing?", mode="blocking", expires=soon)
    ui_page.goto(f"{ui.url}/#/questions")

    heads = ui_page.locator(".q-group-head")
    expect(heads).to_have_count(2)
    expect(heads.nth(0)).to_contain_text("Blocking")
    expect(heads.nth(1)).to_contain_text("Closing")   # the bands are the CLASS
    expect(ui_page.locator(".question-item.warn .q-meta .word.err", has_text="expiring")).to_be_visible()
    assert ui_page.evaluate("document.activeElement.dataset.persist") == "answer-q-b1"


def test_decisions_answer_keeps_focus_across_bus_refresh(ui, ui_page):
    """A bus event does not redraw the list under a reader who is typing: it would drop the focus,
    which on a phone closes the keyboard before the answer lands."""
    ui.seed_run("uir", "20260715-090000", "waiting_user",
                question={"qid": "q-go", "question": "Ship it?", "options": [],
                          "default": "", "asked": "20260715-090000"})
    ui.seed_question("uir", "q-go", "Ship it?", mode="blocking", default="")
    ui_page.goto(f"{ui.url}/#/questions")
    box = ui_page.locator('textarea[data-persist="answer-q-go"]')
    expect(box).to_be_visible()
    box.click()
    box.type("half an answer")
    # a global bus tick arrives while the user is still typing (several a second during a
    # live run)
    ui_page.evaluate(
        "window.dispatchEvent(new CustomEvent('rsched-bus', {detail: {event: 'run_started'}}))")
    assert ui_page.evaluate("document.activeElement.dataset.persist") == "answer-q-go"
    expect(box).to_have_value("half an answer")


def test_decisions_arrow_keys_survive_a_repaint_during_an_answer(ui, ui_page):
    """An answered card leaves the arrow-key order by identity. A list repainted while the answer
    is in flight no longer holds that card's box, and removing it by a stale index would drop
    another question's."""
    ui.seed_question("uir", "q-a", "First?", options=["yes", "no"], asked="20260714-070000")
    ui.seed_question("uir", "q-b", "Second?", options=["yes", "no"], asked="20260714-070100")
    with held_requests(ui_page, "**/api/questions/q-a/answer") as held:
        ui_page.goto(f"{ui.url}/#/questions")
        expect(ui_page.locator('textarea[data-persist="answer-q-b"]')).to_be_visible()

        ui_page.locator(".question-item", has_text="First?").get_by_role(
            "button", name="1 · yes").click()
        until(lambda: held, what="the answer to be sent", page=ui_page)
        ui_page.evaluate("document.querySelectorAll('.answer-input').forEach(n => n.dataset.old = 1)")
        ui.seed_question("uir", "q-c", "Third?", options=["yes", "no"], asked="20260714-070200")
        ui_page.evaluate(
            "window.dispatchEvent(new CustomEvent('rsched-bus', {detail: {event: 'run_state'}}))")
        expect(ui_page.locator(".answer-input[data-old]")).to_have_count(0)   # repainted
    expect(visible_toast(ui_page)).to_contain_text("answered")

    ui_page.locator('textarea[data-persist="answer-q-a"]').focus()
    ui_page.keyboard.press("ArrowDown")
    assert ui_page.evaluate("document.activeElement.dataset.persist") == "answer-q-b"


def test_long_option_label_does_not_overflow(ui, ui_page):
    """An option can be a whole sentence: its button wraps inside the card on a narrow screen
    (F80)."""
    long_opt = ("B: promote clarify sessions to real runs of the clarification routine so "
                "their ids are valid with no addressing bridge required")
    ui_page.set_viewport_size({"width": 400, "height": 900})
    ui.seed_question("uir", "q-long", "Which addressing bridge?",
                     options=[long_opt, "leave as-is"], default="leave as-is")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    expect(card).to_be_visible()
    btn = card.get_by_role("button", name=f"1 · {long_opt}", exact=True)
    expect(btn).to_be_visible()
    card_box = card.bounding_box()
    btn_box = btn.bounding_box()
    # the button's right edge must not extend past the card's right edge (+1px slack)
    assert btn_box["x"] + btn_box["width"] <= card_box["x"] + card_box["width"] + 1, (
        f"option button overflows card: btn right={btn_box['x'] + btn_box['width']}, "
        f"card right={card_box['x'] + card_box['width']}")


def test_decisions_page_access_request_offers_the_four_decisions(ui, ui_page):
    """An access-request record renders the typed decision buttons (allow/deny ×
    now/forever) instead of free-form options; 'allow forever' persists the grant into
    routine.yaml AT CLICK TIME (the web is the one config writer) and files a
    decision-shaped answer the engine can consume."""
    ui.seed_question("uir", "q-req", "May I read the FOO_TOKEN secret?",
                     request=["secret:FOO_TOKEN"])
    ui_page.goto(f"{ui.url}/#/questions")
    panel = ui_page.locator(".question-item", has_text="May I read the FOO_TOKEN")
    expect(panel.locator("code", has_text="secret:FOO_TOKEN")).to_be_visible()
    # a secret request offers "allow once" too since D76 (spent at the next util
    # invocation that receives the var)
    for label in ("allow now", "allow once", "allow forever", "deny now", "never"):
        expect(panel.get_by_role("button", name=label, exact=True)).to_be_visible()
    panel.get_by_role("button", name="allow forever", exact=True).click()
    until((ui.routine_dir("uir") / "inbox" / "answer-q-req.json").exists)
    answer = json.loads((ui.routine_dir("uir") / "inbox" / "answer-q-req.json")
                        .read_text(encoding="utf-8"))
    assert answer["decision"] == "allow_forever"
    cfg = yaml.safe_load((ui.routine_dir("uir") / "routine.yaml").read_text(encoding="utf-8"))
    assert cfg["grants"] == {"secret:FOO_TOKEN": True}
