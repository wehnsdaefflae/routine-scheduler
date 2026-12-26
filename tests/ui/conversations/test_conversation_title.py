"""The conversation header: its title is edited in place and saved on blur, and its saves
happen once per press.
"""

from __future__ import annotations

import yaml
from playwright.sync_api import expect

from ui_helpers import start_conversation, until


def _name(conv_dir) -> str:
    return yaml.safe_load((conv_dir / "routine.yaml").read_text(encoding="utf-8")).get("name", "")


def _retitle(title, text: str) -> None:
    title.fill(text)
    title.evaluate("el => el.blur()")


def test_a_title_renamed_back_is_saved(ui, ui_page):
    _slug, conv_dir = start_conversation(ui, ui_page, "Plan the trip.")
    title = ui_page.locator(".conv-h1")
    expect(title).not_to_have_text("")
    original = title.inner_text().strip()

    _retitle(title, "Trip, renamed")
    until(lambda: _name(conv_dir) == "Trip, renamed", what="the rename to land")
    _retitle(title, original)
    until(lambda: _name(conv_dir) == original, what="the rename back to land")

    # a cleared title is no title: the heading puts the current one back instead of lying
    _retitle(title, "")
    expect(title).to_have_text(original)
    assert _name(conv_dir) == original


def test_a_double_click_saves_once(ui, ui_page):
    """The header's save buttons never disabled themselves, so a double click sent the PATCH
    twice; they go through util.act() now, which holds the button for the request."""
    slug, _conv_dir = start_conversation(ui, ui_page, "Plan the trip.")
    patches: list[str] = []
    ui_page.on("request", lambda r: patches.append(r.url)
               if r.method == "PATCH" and r.url.endswith(f"/api/conversations/{slug}") else None)

    ui_page.locator("summary", has_text="capabilities & budgets").click()
    ui_page.get_by_role("button", name="save budgets").dblclick()
    # a live reply adopts a changed budget (settings/configflow.py), so the toast may not say otherwise
    expect(ui_page.locator("#toast:not([hidden])")).to_have_text(
        "budgets saved — they cap EACH reply; one in progress takes them over at its next turn")
    ui_page.wait_for_timeout(500)
    assert len(patches) == 1, patches
