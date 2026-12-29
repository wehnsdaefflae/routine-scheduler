"""A picture the run looked at is SHOWN in the conversation that asked for it, wherever in the
conversation's own directory it lives, and a file that cannot be served says which door refused it
instead of a bare "(unavailable)", which reads as if the model never got the bytes."""

from __future__ import annotations

from playwright.sync_api import expect

from conversation_page import HEADER, finish_event, seed_transcript
from transcript_page import PNG
from ui_helpers import start_conversation
from ui_shots import shoot


def _looked_at(path: str) -> list[dict]:
    """A turn that opened `path` and was shown it directly."""
    return [
        HEADER,
        {"type": "assistant_action", "turn": 1, "payload": {
            "kind": "view_image", "say": "looking at it", "path": path}},
        {"type": "observation", "turn": 1, "payload": {
            "kind": "view_image", "files": [
                {"path": path, "media_type": "image/png", "native": True}]}},
        finish_event(turns=1),
    ]


def _open_the_work(page):
    """The step a `view_image` is folds away with the rest of the tool work; the reader opens it."""
    fold = page.locator("details.work-fold")
    expect(fold).to_be_visible()
    fold.locator("> summary").click()
    return fold


def test_a_picture_outside_artifacts_is_shown_in_the_thread(ui, ui_page):
    """`state/` is in the conversation's own directory and the run read it there, so the person
    reading the thread sees the picture — not its filename. The artifact panel's door serves
    `artifacts/` and `attachments/` alone; the run's door serves what the routine may read, which
    is why the thread asks that one."""
    _slug, home = start_conversation(ui, ui_page, "Look at the screenshot.")
    (home / "state").mkdir(exist_ok=True)
    (home / "state" / "formation.png").write_bytes(PNG)
    seed_transcript(home, _looked_at("state/formation.png"), turn=1)
    ui_page.reload()
    thumb = _open_the_work(ui_page).locator("img.att-thumb")
    expect(thumb).to_be_visible()
    assert thumb.evaluate("el => [el.src.startsWith('blob:'), el.naturalWidth]") == [True, 1]
    shoot(ui_page, "viewed-picture")


def test_a_file_that_cannot_be_served_says_why(ui, ui_page):
    """The refusal's own words reach the row. "(unavailable)" alone reads as "the model never got
    this file", when what happened is that a door refused to serve it."""
    _slug, home = start_conversation(ui, ui_page, "Look at the screenshot.")
    seed_transcript(home, _looked_at("state/gone.png"), turn=1)
    ui_page.reload()
    said = _open_the_work(ui_page).locator(".img-links .faint.small")
    expect(said).to_be_visible()
    expect(said).to_contain_text("not shown")
    expect(said).to_contain_text("state/gone.png")
    expect(ui_page.locator("img.att-thumb")).to_have_count(0)
    shoot(ui_page, "viewed-refused")
    # the reason is variable-length text from a run, and on a phone there is no hover to recover an
    # ellipsis from: it has to WRAP. Playwright reads the DOM, so only the box can say.
    ui_page.set_viewport_size({"width": 390, "height": 900})
    expect(said).to_be_visible()      # else the overflow measurement below passes on 0 by 0
    cut = said.evaluate_all(
        "ts => ts.filter(t => t.scrollWidth > t.clientWidth + 1).map(t => t.textContent)")
    assert not cut, f"clipped where no hover can recover it: {cut}"
