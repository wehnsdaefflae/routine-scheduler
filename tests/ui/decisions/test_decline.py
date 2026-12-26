"""Declining a decision is one click: a NO on record as a value the asking routine matches, not
prose it has to read (views/decisions/lifecycle.js)."""

from playwright.sync_api import expect

from rsched.core.paths import read_json
from ui_helpers import visible_toast

DECLINE = "[data-decline]"


def _answer_file(ui, qid: str) -> dict:
    return read_json(ui.routine_dir("uir") / "inbox" / f"answer-{qid}.json")


def test_one_click_declines_and_the_card_says_declined(ui, ui_page):
    """The answer file carries `decision: "declined"`, and the receipt reads as a refusal rather
    than as an answer waiting to be read."""
    ui.seed_question("uir", "q-dec", "Should we rebuild the exporter?")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    expect(card).to_be_visible()
    expect(card).to_contain_text("Should we rebuild the exporter?")

    card.locator(DECLINE).click()
    expect(visible_toast(ui_page)).to_contain_text("declined")

    # on disk: the ORDINARY answer payload shape, carrying the value
    answer = _answer_file(ui, "q-dec")
    assert answer["decision"] == "declined"
    assert answer["source"] == "web" and answer["reason"] == ""
    assert answer["text"].split()[0].strip(".,") == "declined"

    # and the answered view, reloaded from the API, renders a REFUSAL rather than an answer
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    ui_page.reload()
    settled = ui_page.locator(".question-item.answered")
    expect(settled).to_be_visible()
    line = settled.locator("summary.q-line")
    expect(line).to_contain_text("declined")
    expect(line).not_to_contain_text("queued")                 # not "answered, queued"
    # the receipt is ONE folded row: its question unfolds with it
    body = settled.locator(":scope > div.q-text")
    expect(body).to_be_hidden()
    line.click()
    expect(body).to_contain_text("rebuild the exporter")


def test_whatever_is_typed_in_the_answer_box_rides_along_as_the_reason(ui, ui_page):
    """Declining stays ONE click: words already typed become the reason, and the receipt shows them,
    so a refusal is never anonymous."""
    ui.seed_question("uir", "q-dec2", "Add a second exporter?")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    card.locator('textarea[data-persist="answer-q-dec2"]').fill("the first one is unused")
    card.locator(DECLINE).click()
    expect(visible_toast(ui_page)).to_contain_text("declined")

    answer = _answer_file(ui, "q-dec2")
    assert answer["reason"] == "the first one is unused"
    assert "the first one is unused" in answer["text"]
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    ui_page.reload()
    expect(ui_page.locator(".question-item.answered summary.q-line")).to_contain_text(
        "declined: the first one is unused")


def test_an_access_request_card_has_no_decline_button_at_all(ui, ui_page):
    """An access request is refused with a typed decision the engine reads, and the decline route
    refuses the record: a visible button that cannot work is worse than none."""
    ui.seed_question("uir", "q-req", "May I write ~/project?",
                     request=["fs-write:~/project"])
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    expect(card.locator(".chip.partial", has_text="access request")).to_be_visible()
    expect(card.locator(DECLINE)).to_have_count(0)
    # the typed decisions ARE the "no" here, and they are still offered
    expect(card.get_by_role("button", name="deny now")).to_be_visible()


def test_a_blocking_card_offers_both_decline_and_defer(ui, ui_page):
    """A blocking question parks a live run. Defer releases it WITHOUT deciding and decline is the
    decision, so both belong on that card."""
    ui.seed_run("uir", "20260715-090000", "waiting_user",
                question={"qid": "q-blk", "question": "Overwrite the export?", "options": [],
                          "default": "keep both", "asked": "20260715-090000"})
    ui.seed_question("uir", "q-blk", "Overwrite the export?", mode="blocking",
                     default="keep both")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item.warn")
    expect(card.get_by_role("button", name="defer to next run")).to_be_visible()
    card.locator(DECLINE).click()
    expect(visible_toast(ui_page)).to_contain_text("declined")
    assert _answer_file(ui, "q-blk")["decision"] == "declined"


def test_a_meta_decision_has_no_decline_button(ui, ui_page):
    """A self-audit decision lives in the report and not as a record, so there is nothing the route
    could decline."""
    ui.seed_question("uir", "q-plain", "An ordinary question?")
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".question-item").locator(DECLINE)).to_have_count(1)
    # no meta decision is seeded here, so the component that builds the control is asked itself
    assert ui_page.evaluate(
        "async () => { const m = await import('/static/views/decisions/lifecycle.js');"
        " return m.lifecycleControls({ qid: 'q-m', meta: true, mode: 'deferred' }, {}).length; }"
    ) == 0
