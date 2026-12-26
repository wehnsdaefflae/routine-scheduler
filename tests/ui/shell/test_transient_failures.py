"""A read that failed is not the answer: the page says that it failed and asks again the next time
the reader wants it, where a kept failure would last as long as the tab."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import start_conversation, unfold, visible_toast


def _fails_once(page, pattern):
    """Answer the first request matching `pattern` with a 503; let every later one through."""
    calls: list[str] = []

    def handle(route):
        calls.append(route.request.url)
        if len(calls) == 1:
            route.fulfill(status=503, json={"detail": "busy, try again"})
        else:
            route.fallback()

    page.route(pattern, handle)
    return calls


def test_a_failed_doc_read_is_asked_again_on_the_next_open(ui, ui_page):
    """The description of a permission, folded and opened again."""
    _fails_once(ui_page, re.compile(r"/api/library/permissions/[^/?]+$"))
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    unfold(ui_page)
    card = ui_page.locator('#sec-permissions + .panel .ability[data-ability="util-authoring"]')
    toggle = card.get_by_role("button", name="full description")
    body = card.locator(".doc-expand-body")

    toggle.click()
    expect(body).to_contain_text("could not load")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.click()
    expect(body).to_contain_text("one subject, one util")


def test_a_failed_vocabulary_read_is_asked_again_on_the_next_visit(ui, ui_page):
    """The module that read it stays loaded across an in-page navigation, and with it whatever it
    kept."""
    _fails_once(ui_page, re.compile(r"/api/gate/kinds$"))
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    gate = ui_page.locator("#sec-run-gate + .panel")
    expect(gate).to_contain_text("could not load the gate's check vocabulary")

    ui_page.evaluate("location.hash = '#/help'")
    ui_page.wait_for_selector("#view h1")
    ui_page.evaluate("location.hash = '#/routine/uir?tab=settings'")
    expect(ui_page.locator("#sec-run-gate + .panel [data-gate-add]")).to_be_visible()


def test_a_command_is_not_sent_as_prose_after_a_failed_catalog_read(ui, ui_page):
    """A command sent as prose is answered, never run. The failed read refuses the send, the text
    stays, and the next send reads the catalog again."""
    slug, _ = start_conversation(ui, ui_page, "hello there")
    calls = _fails_once(ui_page, re.compile(r"/api/conversations/[^/]+/commands$"))
    box = ui_page.locator(".conv-composer textarea").first
    # set without an input event, so the send itself makes the first read
    box.evaluate("(b) => { b.value = '/read_file state/plan.md'; }")
    send = ui_page.locator(".conv-composer").get_by_role("button", name="send", exact=True)
    send.click()
    expect(visible_toast(ui_page)).to_contain_text("not sent")
    expect(box).to_have_value("/read_file state/plan.md")

    with ui_page.expect_request(lambda r: r.url.endswith(f"/{slug}/message")) as sent:
        send.click()
    assert 'name="command"' in (sent.value.post_data_buffer or b"").decode("utf-8", "replace")
    assert len(calls) == 2


def test_the_commands_panel_asks_again_when_it_is_opened_again(ui, ui_page):
    """It says why it is empty and does not stay so."""
    start_conversation(ui, ui_page, "hello there")
    _fails_once(ui_page, re.compile(r"/api/conversations/[^/]+/commands$"))
    button = ui_page.get_by_role("button", name="/ commands")
    panel = ui_page.locator(".cmd-help")
    button.click()
    expect(panel).to_contain_text("commands unavailable — busy, try again")
    button.click()
    expect(panel).to_be_hidden()
    button.click()
    expect(panel.locator(".cmd-row").first).to_be_visible()


def test_a_dock_appears_once_the_daemon_answers(ui, ui_page):
    """A console opened while the daemon starts learns of its screens without a reload."""
    ui.server_cfg.browser_view_url = "http://127.0.0.1:1/vnc.html"
    state = {"down": True}
    ui_page.route(re.compile(r"/api/status$"), lambda r: r.fulfill(
        status=503, json={"detail": "starting"}) if state["down"] else r.fallback())
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("#view h1")
    expect(ui_page.locator("#nav-browser")).to_be_hidden()
    state["down"] = False
    expect(ui_page.locator("#nav-browser")).to_be_visible()
    expect(ui_page.locator("#browser-dock")).to_be_visible()
