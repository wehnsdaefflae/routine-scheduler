"""The controls on a bubble of the chat: ⑂ branch as a labelled word in a reply's footer, the
quieter glyphs in its corner, what each of them is bound to, and which messages carry none."""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from conversation_page import finish_event, phone_page, reply, with_a_reply
from ui_helpers import until

STYLE = "(e) => { const s = getComputedStyle(e); return [s.opacity, s.color]; }"

#: The two inks as the browser resolves them, read off a painted probe.
INKS = """() => ["--ink-2", "--ink-3"].map((token) => {
    const probe = document.createElement("span");
    probe.style.color = `var(${token})`;
    document.body.append(probe);
    const colour = getComputedStyle(probe).color;
    probe.remove();
    return colour;
})"""


def test_the_branch_control_is_a_word_at_reading_contrast(ui, ui_page):
    """Branching is an offer to be taken up, so its control is labelled, stands in the footer row
    the reader is already on, at full opacity and in the reading ink. The corner glyphs stay hidden
    until the bubble is hovered, in the quieter one."""
    with_a_reply(ui, ui_page)
    bubble = reply(ui_page)
    branch = bubble.locator(".msg-meta .branch-from")
    expect(bubble.locator(".branch-from")).to_have_count(1)
    expect(branch).to_have_text("⑂ branch")
    expect(bubble.locator(".rewind-msg")).to_have_count(1)
    expect(bubble.locator(".flag-msg")).to_have_count(1)
    reading, quiet = ui_page.evaluate(INKS)
    assert reading != quiet, "the two inks resolved the same, so this proves nothing"
    assert branch.evaluate(STYLE) == ["1", reading]
    assert bubble.locator(".rewind-msg").evaluate(STYLE) == ["0", quiet]


def test_every_control_shows_at_rest_where_nothing_can_hover(ui, ui_page, browser):
    """A phone has no hover, and an invisible control still takes a tap: the corner glyphs are shown
    at rest there, and the branch control at full contrast as everywhere."""
    slug, _home = with_a_reply(ui, ui_page)
    with phone_page(ui, browser) as page:
        page.goto(f"{ui.url}/#/conversations/{slug}")
        assert page.evaluate("matchMedia('(hover: none)').matches"), "not a no-hover pointer"
        bubble = reply(page)
        branch = bubble.locator(".branch-from")
        expect(branch).to_be_visible()
        expect(branch).to_have_text("⑂ branch")
        assert branch.evaluate(STYLE)[0] == "1"
        for control in ("copy-msg", "rewind-msg", "flag-msg"):
            opacity = float(bubble.locator(f".{control}").evaluate(STYLE)[0])
            assert opacity > 0, f".{control} is invisible where nothing can hover"


def test_a_message_of_the_person_carries_no_branch_control(ui, ui_page):
    """Only a reply is a turn boundary. A fork offered between two turns would have to invent its
    fork point."""
    with_a_reply(ui, ui_page)
    expect(ui_page.locator(".msg.assistant .branch-from")).to_have_count(1)
    expect(ui_page.locator(".msg.user")).to_have_count(1)
    expect(ui_page.locator(".msg.user .branch-from")).to_have_count(0)


def test_rewinding_to_a_reply_posts_that_replys_own_turn(ui, ui_page):
    """The cut point is the reply that was pressed, confirmed once and never typed. The server's
    half is held by tests/web/runs/test_run_continue.py."""
    with_a_reply(ui, ui_page)
    posted: list[dict] = []

    def rewound(route):
        posted.append(route.request.post_data_json)
        route.fulfill(json={"ok": True, "kept_through_turn": 2, "archive": "rewind-x.jsonl"})

    ui_page.route(re.compile(r"/rewind$"), rewound)
    rewind = reply(ui_page).locator(".rewind-msg")
    expect(rewind).to_have_attribute("data-rewind-turn", "2")
    rewind.click()
    ui_page.locator(".modal-overlay").get_by_role("button", name="rewind", exact=True).click()
    until(lambda: posted, what="the rewind POST", page=ui_page)
    assert posted == [{"turn": 2}], json.dumps(posted)


def test_a_reply_shows_which_earlier_message_it_answers(ui, ui_page):
    """A finish that names an earlier message carries the same reference chip a person's own reply
    to a message has."""
    said = "Answering your deploy-target question."
    with_a_reply(ui, ui_page, events=[
        finish_event(said, reply_to="your question about the deploy target")])
    expect(reply(ui_page, said).locator(".reply-ref")).to_contain_text(
        "your question about the deploy target")
