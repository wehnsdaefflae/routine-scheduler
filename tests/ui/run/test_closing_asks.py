"""The closing asks on a run's finish banner: answered where the result is read, their proposed
config change taken there too, and what was said kept and revisable."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

from rsched.core.paths import read_json
from ui_helpers import answer_waiting, stored_config, visible_toast

QID, TS = "q-20261101-158000-1", "20261101-158000"


def _finished_run_with(ui, slug: str, ts: str, payload_extra: dict):
    run_dir = ui.seed_run(slug, ts, "finished", summary="done")
    finish = {"ts": "2026-11-01T15:05:00+00:00", "type": "finish", "turns": 3,
              "usage_total": {"in": 10, "out": 5},
              "payload": {"status": "ok", "summary": "**Work:** the thing is done.",
                          "authored": True, **payload_extra}}
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(finish) + "\n")
    return run_dir


def test_a_closing_ask_is_answerable_on_the_finish_banner(ui, ui_page):
    """One question with its options as buttons inside the banner: the answer is one click from the
    result it is about."""
    _finished_run_with(ui, "uica", "20261101-150000", {"closing_asks": [
        {"qid": "q-20261101-150000-7", "question": "keep polling hourly?",
         "options": ["hourly", "daily"], "default": "I keep polling hourly"}]})
    ui_page.goto(f"{ui.url}/#/run/uica:20261101-150000")
    banner = ui_page.locator(".finish-banner")
    expect(banner).to_have_count(1)
    block = banner.locator("[data-closing-asks]")
    expect(block).to_have_count(1)                      # present before anything about it
    expect(block).to_have_attribute("data-closing-asks", "1")
    ask = block.locator('.closing-ask[data-qid="q-20261101-150000-7"]')
    expect(ask).to_have_count(1)
    expect(ask).to_contain_text("keep polling hourly?")
    # it says the run did NOT wait on this — a block of questions under a finished run would
    # otherwise read as something having gone wrong
    expect(block).to_contain_text("finished without the answer")
    # the options are real buttons of the ONE answer form, and its default line is there
    for label in ("hourly", "daily"):
        expect(ask.get_by_role("button", name=label)).to_have_count(1)
    expect(ask).to_contain_text("I keep polling hourly")


def test_several_closing_asks_each_get_their_own_form(ui, ui_page):
    """They were asked together only in the sense that one run asked them; each is answered on
    its own, so each renders its own form rather than one form for the batch.
    """
    _finished_run_with(ui, "uicb", "20261101-151000", {"closing_asks": [
        {"qid": "q-20261101-151000-4", "question": "first question?", "options": ["a"]},
        {"qid": "q-20261101-151000-5", "question": "second question?", "options": ["b"]}]})
    ui_page.goto(f"{ui.url}/#/run/uicb:20261101-151000")
    block = ui_page.locator(".finish-banner [data-closing-asks]")
    expect(block).to_have_count(1)
    expect(block).to_have_attribute("data-closing-asks", "2")
    expect(block.locator(".closing-ask")).to_have_count(2)
    expect(block).to_contain_text("finished without the answers")   # plural wording
    expect(block.locator(".answer-input")).to_have_count(2)


def test_a_finish_with_no_closing_asks_shows_no_block_at_all(ui, ui_page):
    """Most runs ask nothing: the engine then sends no list, and the banner shows no trace of one."""
    _finished_run_with(ui, "uicc", "20261101-152000", {})
    ui_page.goto(f"{ui.url}/#/run/uicc:20261101-152000")
    banner = ui_page.locator(".finish-banner")
    expect(banner).to_have_count(1)
    expect(banner).to_contain_text("the thing is done")
    expect(banner.locator("[data-closing-asks]")).to_have_count(0)


def test_answering_on_the_banner_posts_to_the_one_answer_route(ui, ui_page):
    """No second poster: this surface uses the same `POST /api/questions/<qid>/answer` every
    other one does, which is what keeps the answer shape from forking (`answer-form.js`'s own
    header says so).
    """
    _finished_run_with(ui, "uicd", "20261101-153000", {"closing_asks": [
        {"qid": "q-20261101-153000-2", "question": "which shape?", "options": ["left"]}]})
    ui_page.goto(f"{ui.url}/#/run/uicd:20261101-153000")
    button = ui_page.locator('.closing-ask[data-qid="q-20261101-153000-2"]').get_by_role(
        "button", name="left")
    expect(button).to_have_count(1)
    with ui_page.expect_request(
            lambda r: r.method == "POST"
            and r.url.endswith("/api/questions/q-20261101-153000-2/answer")) as sent:
        button.click()
    assert sent.value.post_data_json.get("text") == "left", sent.value.post_data_json


def test_what_you_answered_stays_on_the_banner_with_a_way_to_change_it(ui, ui_page):
    """The receipt keeps what was said and offers to revise it where the reader already is, as the
    Decisions page does (F525)."""
    # On the harness's ONE real routine (`uir`): the record behind the banner payload has to be
    # FINDABLE, and `decisions/catalog.find_question` walks only dirs carrying a routine.yaml —
    # the other tests here need no record, so they can use a bare seeded slug.
    ui.seed_question("uir", "q-20261101-154000-3", "which shape?", options=["left"])
    _finished_run_with(ui, "uir", "20261101-154000", {"closing_asks": [
        {"qid": "q-20261101-154000-3", "question": "which shape?", "options": ["left"]}]})
    ui_page.goto(f"{ui.url}/#/run/uir:20261101-154000")
    ask = ui_page.locator('.closing-ask[data-qid="q-20261101-154000-3"]')
    expect(ask.get_by_role("button", name="left")).to_have_count(1)

    ask.get_by_role("button", name="left").click()

    expect(ask).to_contain_text("left")                      # your own words, kept
    expect(ask).to_contain_text("it reaches the next run")
    revise = ask.get_by_role("button", name="revise", exact=True)
    expect(revise).to_have_count(1)
    # …and the answer box is gone: the receipt REPLACES the form rather than sitting beside it,
    # so one ask never shows an open box and a settled answer at the same time.
    expect(ask.locator(".answer-input")).to_have_count(0)


def test_revising_on_the_banner_posts_the_new_text_to_the_revise_route(ui, ui_page):
    """The whole point of the affordance: answering one of three closing asks and then wanting
    to extend it is ordinary. It goes to the SAME `/revise` route the Decisions page uses, which
    rewrites a queued answer and re-queues one a run already read — not to a second route built
    for this surface.
    """
    # The durable record BEHIND the banner payload, on the harness's one real routine: a live
    # closing ask always has one (`questions.file_question` wrote it), `/revise` 404s
    # without it, and `find_question` only walks dirs carrying a routine.yaml — so a test that
    # seeded the finish event alone would prove the button posts and nothing more.
    ui.seed_question("uir", "q-20261101-155000-6", "which shape?", options=["left"])
    _finished_run_with(ui, "uir", "20261101-155000", {"closing_asks": [
        {"qid": "q-20261101-155000-6", "question": "which shape?", "options": ["left"]}]})
    ui_page.goto(f"{ui.url}/#/run/uir:20261101-155000")
    ask = ui_page.locator('.closing-ask[data-qid="q-20261101-155000-6"]')
    ask.get_by_role("button", name="left").click()
    ask.get_by_role("button", name="revise", exact=True).click()

    box = ask.locator(".answer-input")
    expect(box).to_have_count(1)
    expect(box).to_have_value("left")                  # it opens on what you said, not empty
    box.fill("left, and keep the old one for a week")
    with ui_page.expect_request(
            lambda r: r.method == "POST"
            and r.url.endswith("/api/questions/q-20261101-155000-6/revise")) as sent:
        ask.get_by_role("button", name="save revision", exact=True).click()
    assert sent.value.post_data_json == {"text": "left, and keep the old one for a week"}, \
        sent.value.post_data_json
    expect(ask).to_contain_text("keep the old one for a week")   # the receipt shows the new text


# ---- the RELOAD half: the payload is written once, at finish, so the client reconciles


def test_an_ask_answered_before_the_reload_shows_its_receipt_not_a_fresh_box(ui, ui_page):
    """The finish payload is written once and still names an ask answered since, so the banner
    reads the live row: a reload shows the receipt, not a fresh box for a settled question."""
    qid = "q-20261101-156000-8"
    ui.seed_question("uir", qid, "which shape?", options=["left"])
    answer_waiting(ui, qid, "left, and keep the old one")
    _finished_run_with(ui, "uir", "20261101-156000", {"closing_asks": [
        {"qid": qid, "question": "which shape?", "options": ["left"]}]})
    ui_page.goto(f"{ui.url}/#/run/uir:20261101-156000")
    ask = ui_page.locator(f'.closing-ask[data-qid="{qid}"]')
    expect(ask).to_have_count(1)
    expect(ask).to_contain_text("left, and keep the old one")       # the words, after a reload
    expect(ask).to_contain_text("it reaches the next run")
    expect(ask.get_by_role("button", name="revise", exact=True)).to_have_count(1)
    expect(ask.locator(".answer-input")).to_have_count(0)           # and NO second answer box


def test_an_ask_still_open_keeps_its_answer_box_after_the_pass(ui, ui_page):
    """The bound on the reconciliation, and the reason it acts on a POSITIVE fact only. It must
    never take away the one control the reader came for: an ask the server reports as open and
    unanswered is left exactly as it was, and so is one with no durable record behind it at all.
    """
    qid = "q-20261101-157000-9"
    ui.seed_question("uir", qid, "which shape?", options=["left"])
    _finished_run_with(ui, "uir", "20261101-157000", {"closing_asks": [
        {"qid": qid, "question": "which shape?", "options": ["left"]}]})
    ui_page.goto(f"{ui.url}/#/run/uir:20261101-157000")
    ask = ui_page.locator(f'.closing-ask[data-qid="{qid}"]')
    expect(ask.get_by_role("button", name="left")).to_have_count(1)
    expect(ask.locator(".answer-input")).to_have_count(1)
    expect(ask.get_by_role("button", name="revise", exact=True)).to_have_count(0)


def test_a_revision_the_server_refuses_is_said_and_keeps_the_editor(ui, ui_page):
    """A failed save must not look like nothing happened: the reason is said, and the words typed
    stay in an editor whose buttons work again."""
    qid = "q-20261101-156000-1"
    ui.seed_question("uir", qid, "which shape?", options=["left"])
    _finished_run_with(ui, "uir", "20261101-156000", {"closing_asks": [
        {"qid": qid, "question": "which shape?", "options": ["left"]}]})
    ui_page.route(f"**/api/questions/{qid}/revise", lambda route: route.fulfill(
        status=500, content_type="application/json",
        body=json.dumps({"detail": "the disk is full"})))
    ui_page.goto(f"{ui.url}/#/run/uir:20261101-156000")
    ask = ui_page.locator(f'.closing-ask[data-qid="{qid}"]')
    ask.get_by_role("button", name="left").click()
    ask.get_by_role("button", name="revise", exact=True).click()
    ask.locator(".answer-input").fill("left, then right")
    ask.get_by_role("button", name="save revision", exact=True).click()

    expect(visible_toast(ui_page)).to_contain_text("the disk is full")
    expect(ask.locator(".answer-input")).to_have_value("left, then right")
    expect(ask.get_by_role("button", name="save revision", exact=True)).to_be_enabled()


# ---- the config change an ask proposes: the finish payload does not carry it, the live row does


def _asks_for_turns(ui, page, *, answered: str = "", **record):
    """The banner's ask whose live record proposes 600 turns; `answered` is what was said to it
    before the page opened, `record` is merged into the filed question."""
    ui.seed_question("uir", QID, "Raise the turn budget to 600?",
                     extra={"config_patch": {"budgets": {"max_turns": 600}}, **record})
    if answered:
        answer_waiting(ui, QID, answered, config_patch_applied=False)
    _finished_run_with(ui, "uir", TS, {"closing_asks": [
        {"qid": QID, "question": "Raise the turn budget to 600?"}]})
    page.goto(f"{ui.url}/#/run/uir:{TS}")
    ask = page.locator(f'.finish-banner .closing-ask[data-qid="{QID}"]')
    expect(ask.locator("[data-config-proposal]")).to_contain_text("budgets")
    return ask


def _turns(ui) -> int | None:
    return stored_config(ui).get("budgets", {}).get("max_turns")


def test_a_proposed_change_is_applied_from_the_banner(ui, ui_page):
    """Applying it is the answer: the config holds the change, the asking routine's record says it
    was applied, and the form gives way to the receipt, so nothing is left to send twice."""
    ask = _asks_for_turns(ui, ui_page)
    expect(ask).to_contain_text("answering never applies it")
    ask.get_by_role("button", name="approve & apply").click()
    expect(ask).to_contain_text("the config change was applied")
    expect(ask.get_by_role("button", name="revise", exact=True)).to_be_visible()
    expect(ask.locator(".answer-input")).to_have_count(0)
    expect(ask.get_by_role("button", name="approve & apply")).to_have_count(0)
    assert _turns(ui) == 600
    filed = read_json(ui.routine_dir("uir") / "inbox" / f"answer-{QID}.json")
    assert filed["config_patch_applied"] is True, filed


def test_a_change_whose_target_is_gone_is_never_said_to_be_on_offer(ui, ui_page):
    ask = _asks_for_turns(ui, ui_page, config_target="long-gone")
    expect(ask).to_contain_text("nothing can apply this change")
    expect(ask.get_by_role("button", name="approve & apply")).to_have_count(0)
    ask.locator(".answer-input").fill("Ok")
    ask.get_by_role("button", name="answer", exact=True).click()
    expect(ask).to_contain_text("NOT applied, and nothing here can apply it")
    expect(ask).not_to_contain_text("approve it here")


@pytest.mark.parametrize("before_opening", [True, False], ids=["on an earlier visit", "just now"])
def test_an_answer_leaves_the_proposed_change_on_offer(ui, ui_page, before_opening):
    """Answering applies nothing, and the ask says so; applying it afterwards corrects the record
    and keeps the operator's own words, whichever visit they were said on."""
    ask = _asks_for_turns(ui, ui_page, answered="Ok" if before_opening else "")
    if not before_opening:
        ask.locator(".answer-input").fill("Ok")
        ask.get_by_role("button", name="answer", exact=True).click()
    expect(ask).to_contain_text("“Ok”")
    expect(ask).to_contain_text("NOT applied")
    assert _turns(ui) != 600

    ask.get_by_role("button", name="approve & apply").click()
    expect(ask).to_contain_text("the config change was applied")
    expect(ask).not_to_contain_text("NOT applied")
    expect(ask).to_contain_text("“Ok”")
    filed = read_json(ui.routine_dir("uir") / "inbox" / f"answer-{QID}.json")
    assert (filed["text"], filed["config_patch_applied"]) == ("Ok", True), filed
    assert _turns(ui) == 600
