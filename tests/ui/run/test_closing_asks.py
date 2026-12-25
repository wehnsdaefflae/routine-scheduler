"""The CLOSING asks on a finish banner, in the browser — D212 increment (b)."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from ui_helpers import visible_toast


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
    """One question, its options as buttons, inside the finish banner. The point of the
    increment: the answer is one click away where the result is read, instead of a card on a
    page he visits separately.
    """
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
    """The overwhelming majority of runs. The engine omits the key rather than sending an empty
    list, and the banner must look exactly as it did before this increment.
    """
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


# ---- the REVISABLE half of the brief (D212): "answered AND revisable in the final summary"


def test_what_you_answered_stays_on_the_banner_with_a_way_to_change_it(ui, ui_page):
    """Answering here used to be final the moment it posted: the form locked and nothing came
    after it. The Decisions page has had a revise path since F525, and the operator's brief asks
    for the answer to be *revisable in the run's final summary* — so the receipt keeps what you
    said and offers the same affordance where you are already reading.
    """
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


# ---- the RELOAD half (R3851): the payload is written once, at finish, so the client reconciles


def _answered(ui, slug: str, qid: str, text: str):
    """The inbox answer file the engine writes when the operator answers, which is what
    `decisions/catalog._mark_answered` derives `answered` + `answer` from while the pending record
    still waits for the next run to consume it.
    """
    inbox = ui.routines / slug / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / f"answer-{qid}.json").write_text(
        json.dumps({"qid": qid, "text": text, "source": "web"}), encoding="utf-8")


def test_an_ask_answered_before_the_reload_shows_its_receipt_not_a_fresh_box(ui, ui_page):
    """The finish payload is written ONCE, at finish, and selects the run's own OPEN asks, so an
    ask answered after that is still on the banner as an ask; the receipt used to be reachable
    only in the session that answered. A reload therefore offered a fresh answer box for a
    question already answered — the operator's brief says those answers stay revisable in the
    run's final summary, and they stayed revisable only until F5.
    """
    qid = "q-20261101-156000-8"
    ui.seed_question("uir", qid, "which shape?", options=["left"])
    _answered(ui, "uir", qid, "left, and keep the old one")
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
