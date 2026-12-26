"""The sign-in gate: a rejected credential opens it again and is dropped, so no browser is stranded
with a token that cannot do what its reader asks, and only the credential a request carried may be
dropped for it."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import ROUTINE_TOKEN, TOKEN, round_trip, until

STATUS = re.compile("/api/status$")
STORED = "localStorage.getItem('rsched_token')"


def _sign_in(page, token: str) -> None:
    page.fill(".token-gate input", token)
    page.click(".token-gate button")
    expect(page.locator(".token-gate")).to_have_count(0)


def test_a_late_rejection_of_the_old_token_keeps_the_new_one(ui, page):
    """The requests in flight with a stale token are not all rejected at once: one that answers after
    the reader signed in again must not clear the token that was just accepted."""
    page.add_init_script("localStorage.setItem('rsched_token', 'stale-token')")
    held = []

    def hold_the_first(route):
        if held:
            route.continue_()
        else:
            held.append(route)

    page.route(STATUS, hold_the_first)
    try:
        page.goto(ui.url)
        expect(page.locator(".token-gate")).to_be_visible()
        until(lambda: held, what="the boot's status read", page=page)
        _sign_in(page, TOKEN)
    finally:
        for route in held:
            route.continue_()
    assert held[0].request.response().status == 401
    round_trip(page)
    expect(page.locator("#view h1")).to_be_visible()     # the boot completes on the new token
    expect(page.locator(".token-gate")).to_have_count(0)
    assert page.evaluate(STORED) == TOKEN


def test_the_routines_token_reads_and_its_first_change_opens_the_gate(ui, page):
    """The token a routine holds draws the pages and may change nothing (web/auth.py). The refusal is
    a way back IN: the token is dropped, so a reload does not strand the browser, and the operator's
    own signs in."""
    page.add_init_script(f"localStorage.setItem('rsched_token', {ROUTINE_TOKEN!r})")
    page.goto(ui.url)
    expect(page.locator(".topbar")).to_be_visible()
    # not awaited: the page's own first POST may have opened the gate already, and the call then
    # waits behind it
    page.evaluate("""() => { import('/static/data/api.js').then(
        (m) => m.api('/api/lanes', { method: 'POST', body: { name: 'L' } }).catch(() => {})); }""")
    expect(page.locator(".token-gate")).to_contain_text("routine token")
    assert page.evaluate(STORED) is None
    _sign_in(page, TOKEN)
    assert page.evaluate(STORED) == TOKEN
