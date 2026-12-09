"""The Decisions page shows what waits and nothing else: an OPEN card renders its whole question with no "read all" step, a filter chip with nothing behind it is hidden rather than greyed, and the keyboard hint appears only while there is a card to answer — the operator read every open card in full, so the clamp cost a click per card, and nine `· 0` chips read as nine things to check."""

import json

from playwright.sync_api import expect

LONG = "A merge queue for main\n\n" + "\n\n".join(
    f"Claim {n}: the same sentence repeated so the rendered body is unmistakably taller than "
    f"twelve lines of prose at any plausible viewport." for n in range(1, 9))


def test_an_open_card_renders_its_whole_question(ui, ui_page):
    """The last claim is on screen without a click, and no card offers to read all of itself."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-long", LONG, asked="20260714-070000")

    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="A merge queue for main")
    expect(card).to_have_count(1)
    expect(card.get_by_text("Claim 8")).to_be_visible()
    expect(card.get_by_role("button", name="read all")).to_have_count(0)
    assert card.locator(".q-text").evaluate("n => n.scrollHeight <= n.clientHeight + 1")


def test_empty_chips_hide_and_the_hint_follows_what_is_open(ui, ui_page):
    """Present first, absent second: the open card and its chip are on the page before the
    absence of the zero chips means anything; answering the card takes the hint away."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-open", "Rename fau's two ladder keys?", asked="20260714-070000")

    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".kbd-hint")).to_be_visible()
    ui_page.get_by_label("Filter and sort decisions").click()
    expect(ui_page.get_by_role("button", name="All 1")).to_be_visible()
    expect(ui_page.get_by_role("button", name="Blocking 0")).to_have_count(0)
    expect(ui_page.get_by_role("button", name="Snoozed 0")).to_have_count(0)

    inbox = ui.routine_dir("uir") / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "answer-q-open.json").write_text(json.dumps(
        {"qid": "q-open", "text": "yes", "source": "web", "ts": "t"}), encoding="utf-8")
    ui_page.reload()
    expect(ui_page.locator(".q-count")).to_have_text("Nothing waits on you.")
    expect(ui_page.locator(".kbd-hint")).to_be_hidden()
