"""A decision that ASKS ABOUT a picture shows the picture. R4352, in the user's own words: "you
need a way to present me with arbitrary web media inside of the conversation, as part of your
responses, and especially as part of decisions you want me to make. the back and forth with the
image names is unbearable." A card listing filenames is a decision nobody can take."""

from __future__ import annotations

from playwright.sync_api import expect

from transcript_page import PNG
from ui_shots import shoot
from viewports import PHONE, WIDE

TS = "20260714-070000"
ASKS_ABOUT_A_PICTURE = """Which crop do you want on the flyer?

![the wide crop](artifacts/wide.png)

The other one is narrower."""


def _seed(ui, page, question: str = ASKS_ABOUT_A_PICTURE) -> None:
    """One open decision of `uir`, filed by a run of its own, whose deliverable is a real PNG."""
    run_dir = ui.seed_run("uir", TS, "finished")
    art = run_dir.parent.parent / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    (art / "wide.png").write_bytes(PNG)
    ui.seed_question("uir", "q-crop", question, options=["the wide one", "the narrow one"],
                     asked=TS)
    page.set_viewport_size(WIDE)


def test_a_card_renders_the_picture_its_question_names(ui, ui_page):
    """Fetched through the authed route and handed to the <img> as a blob: an `<img src>` carries
    no Authorization header, so a card that simply pointed at the path would show nothing."""
    _seed(ui, ui_page)
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item").first
    expect(card).to_be_visible()
    img = card.locator("img.md-img")
    expect(img).to_be_visible()
    # really decoded, not a 1-pixel promise of one: naturalWidth is 0 for a src that failed
    assert img.evaluate("el => [el.src.startsWith('blob:'), el.naturalWidth]") == [True, 1]
    assert "![the wide crop]" not in card.inner_text()   # the token is consumed, not shown raw
    expect(card.locator("textarea")).to_be_visible()     # …on the card that carries the answer
    shoot(ui_page, "decision-with-a-picture")


def test_a_picture_that_cannot_be_served_says_so_instead_of_breaking(ui, ui_page):
    """The reason, not a broken image: a run may name a file that is gone, and "nothing at all"
    reads as "the run never made this"."""
    _seed(ui, ui_page, "Which crop?\n\n![the gone crop](artifacts/gone.png)")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item").first
    said = card.locator(".faint.small", has_text="not shown")
    expect(said).to_be_visible()
    expect(said).to_contain_text("artifacts/gone.png")
    expect(card.locator("img.md-img")).to_have_count(0)


def test_the_picture_does_not_push_the_card_wider_than_the_phone(ui, ui_page):
    """A screenshot a run wrote is any size at all; the card is the one column a phone has."""
    _seed(ui, ui_page)
    ui_page.set_viewport_size(PHONE)
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item").first
    expect(card).to_be_visible()
    expect(card.locator("img.md-img")).to_be_visible()
    overflow = ui_page.evaluate(
        "() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 0, f"the page scrolls sideways by {overflow}px on a phone"
