"""The messages waiting for the next self-audit run, on the Messages page: a comment on an item joins
them, and each can be revised or withdrawn there until the run reads it."""

from __future__ import annotations

import base64
import json

from playwright.sync_api import expect

from messages_page import open_messages, seed_record
from rsched.core.paths import atomic_write_json

#: A 1x1 PNG: a decoded width of 1 proves that its bytes arrived.
PIXEL = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842"
                         "iQAAAABJRU5ErkJggg==")


def _queued(ui) -> list[str]:
    """The texts of the messages in the self-audit's inbox: one file each."""
    return [json.loads(path.read_text(encoding="utf-8"))["text"]
            for path in (ui.routines / "self-audit" / "inbox").glob("msg-*.json")]


def test_a_comment_on_an_item_is_queued_revised_and_withdrawn_in_place(ui, ui_page, make_routine):
    """The run reads which item it is about. A revision replaces the text of the SAME message, so
    the run reads one comment and not two."""
    seed_record(ui, make_routine)
    open_messages(ui, ui_page)
    card = ui_page.locator("#ref-F1")
    card.locator("textarea").fill("please fix this first")
    card.locator("button", has_text="send comment").click()
    expect(ui_page.locator(".pending-item", has_text="please fix this first")).to_be_visible()
    assert _queued(ui) == ["[AUDIT feedback · finding F1] please fix this first"]

    # the queued comment stands in the item's own box again
    expect(card.locator("textarea")).to_have_value("please fix this first")
    card.locator("textarea").fill("actually, do this instead")
    card.locator("button", has_text="update comment").click()
    expect(ui_page.locator(".pending-item", has_text="actually, do this instead")).to_be_visible()
    assert _queued(ui) == ["[AUDIT feedback · finding F1] actually, do this instead"]

    card.locator("button", has_text="withdraw").click()
    expect(ui_page.locator(".pending-item")).to_have_count(0)
    assert _queued(ui) == []


def test_a_message_from_the_routines_page_waits_here_too(ui, ui_page, make_routine):
    """This page has no composer of its own: the routine's page queues a message, and this list
    revises and withdraws it."""
    seed_record(ui, make_routine)
    open_messages(ui, ui_page)
    expect(ui_page.locator("h2", has_text="Message the next run")).to_have_count(0)

    ui_page.goto(f"{ui.url}/#/routine/self-audit")
    ui_page.locator(".msg-composer textarea").fill("focus on the daemon logging")
    ui_page.locator("button", has_text="Queue for next run").click()
    expect(ui_page.locator(".msg-item", has_text="focus on the daemon logging")).to_be_visible()

    open_messages(ui, ui_page)
    row = ui_page.locator(".pending-item", has_text="focus on the daemon logging")
    expect(row).to_be_visible()
    assert _queued(ui) == ["focus on the daemon logging"]
    row.locator("button", has_text="edit").click()
    box = ui_page.locator(".pending-item textarea")
    expect(box).to_have_value("focus on the daemon logging")
    box.fill("focus on the scheduler instead")
    ui_page.locator(".pending-item button", has_text="save").click()
    expect(ui_page.locator(".pending-item", has_text="focus on the scheduler instead")
           ).to_be_visible()
    assert _queued(ui) == ["focus on the scheduler instead"]

    ui_page.locator(".pending-item button", has_text="withdraw").click()
    expect(ui_page.locator(".pending-item")).to_have_count(0)
    assert _queued(ui) == []


def test_a_queued_messages_picture_is_shown_on_this_page(ui, ui_page, make_routine):
    """Its thumbnail is drawn from bytes read through the signed-in route: an element without a
    picture would satisfy a look for the element."""
    seed_record(ui, make_routine)
    home = ui.routines / "self-audit"
    (home / "attachments").mkdir(parents=True, exist_ok=True)
    (home / "attachments" / "shot.png").write_bytes(PIXEL)
    (home / "inbox").mkdir(parents=True, exist_ok=True)
    atomic_write_json(home / "inbox" / "msg-20261108-150000-att.json",
                      {"text": "have a look at this\n\n[attached files] attachments/shot.png",
                       "ts": "2026-11-08T15:00:00+00:00", "via": "user", "source": "user",
                       "attachments": ["attachments/shot.png"]})
    open_messages(ui, ui_page)
    thumb = ui_page.locator(".pending-item", has_text="have a look at this").locator(
        "img.att-thumb")
    expect(thumb).to_have_js_property("naturalWidth", 1)
    assert thumb.get_attribute("src").startswith("blob:")
