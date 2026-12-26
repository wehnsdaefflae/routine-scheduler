"""Sending a message continues the conversation on screen: the view follows the resumed run and
rebuilds nothing."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import round_trip, start_conversation, until, watch_requests

#: The run the stub runner resumes a finished conversation to (tests/ui/conftest.py): seeded as the
#: conversation's own, so the resume lands on the run the view already follows, as a real one does.
RESUMED_TS = "20260715-120001"
REATTACH_MS = 1000      # past the moment the view takes the resumed run up again


def test_a_send_resumes_the_tail_instead_of_remounting_the_view(ui, ui_page):
    """The echo of the sent message stands and neither the conversation's detail nor the library is
    read again: a rebuilt view would lose the reader's place for every message."""
    slug, _home = start_conversation(ui, ui_page, "Plan the trip.")
    ui.seed_run(slug, RESUMED_TS, "finished", home=ui.conversations, summary="here is the plan")
    ui_page.clock.install()
    ended: list[str] = []
    ui_page.on("websocket", lambda ws: ws.on("close", lambda _ws: ended.append(ws.url)))
    with ui_page.expect_response(re.compile(r"/api/library$")):       # the last of the mount's reads
        ui_page.reload()
    expect(ui_page.locator(".conv-composer")).to_be_visible()
    # only a tail that ENDED is resumed; one whose stream is still open carries the reply itself
    until(lambda: any("/api/runs/" in url for url in ended),
          what="the end of the finished run's stream", page=ui_page)
    round_trip(ui_page)

    rebuilt = watch_requests(ui_page, re.compile(rf"/api/library$|/api/conversations/{slug}$"))
    ui_page.locator(".conv-view textarea").last.fill("and book the train")
    with ui_page.expect_request(re.compile(r"/api/runs/.+/transcript")):
        ui_page.get_by_role("button", name="send").click()
        expect(ui_page.locator(".msg.user.pending")).to_be_visible()
        ui_page.clock.run_for(REATTACH_MS)
    round_trip(ui_page)
    assert rebuilt == []
    expect(ui_page.locator(".msg.user.pending")).to_be_visible()
