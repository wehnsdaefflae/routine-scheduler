"""What people write into a run is drawn as they meant it wherever the transcript is mounted, a file
they attached stands with it, and neither the file nor captured output hands out more than it
shows."""

from __future__ import annotations

import re
import time

import pytest
from playwright.sync_api import expect

from artifacts_on_page import PROBE, SVG_PROBE, what_it_read
from conversation_page import seed_transcript
from rsched.redaction.needles import REDACTED
from transcript_page import PNG, action, observation
from ui_helpers import round_trip, watch_requests

TS = "20260905-130000"

ANSWER = "take **B** — see `run.py` at https://example.com/docs\n\n- first\n- second"
MESSAGE = "look **deeper** at `engine/loop/loop.py`"


def _attach(ui, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        path = ui.routine_dir("uir") / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


@pytest.mark.parametrize("mounted", ["run", "activity"])
def test_a_message_and_an_answer_render_their_markdown_and_picture(ui, ui_page, mounted):
    """The run's own page and a row unfolded in the Messages page's feed mount one renderer: bold
    text, code, a list and a bare address are drawn and not shown as typed, and an attached picture
    is loaded through the route that asks for the token."""
    ts = time.strftime("%Y%m%d-070000")          # the feed shows the last days alone
    seed_transcript(ui.routine_dir("uir"), [
        {"type": "header", "run_id": f"uir:{ts}"},
        {"type": "answer", "turn": 1, "payload": {"qid": "q1", "source": "web", "text": ANSWER}},
        {"type": "user_injection", "turn": 2, "payload": {
            "source": "web", "text": MESSAGE, "attachments": ["attachments/shot.png"]}}], ts=ts)
    _attach(ui, {"attachments/shot.png": PNG})
    if mounted == "run":
        ui_page.goto(f"{ui.url}/#/run/uir:{ts}")
        rows = ui_page.locator(".run-main")
    else:
        ui_page.goto(f"{ui.url}/#/messages")
        ui_page.locator("details.activity-panel > summary").click()
        ui_page.locator(".activity-panel .logrow .rowhead").first.click()
        rows = ui_page.locator(".activity-panel .logrow.open .logbody")
    answer, message = rows.locator(".ev.answer"), rows.locator(".ev.injection")
    expect(answer).to_contain_text("answer (web): take B")
    expect(answer.locator(".md strong")).to_have_text("B")
    expect(answer.locator(".md code")).to_have_text("run.py")
    expect(answer.locator(".md ul li")).to_have_count(2)
    link = answer.locator('.md a[href="https://example.com/docs"]')
    expect(link).to_have_attribute("target", "_blank")
    expect(link).to_have_attribute("rel", "noopener noreferrer")
    expect(message).to_contain_text("user: look deeper at")
    expect(message.locator(".md strong")).to_have_text("deeper")
    expect(message.locator(".md code")).to_have_text("engine/loop/loop.py")
    expect(message.locator("img.att-thumb")).to_have_attribute("src", re.compile("^blob:"))


def test_an_attachment_that_can_run_a_script_opens_sandboxed(ui, ui_page):
    """A blob has the console's own origin, so a file opened as one could read the operator's token
    out of the browser. Such a file opens in a frame whose origin is its own: its script runs and
    finds nothing. Its thumbnail still shows a picture, since an image runs no script."""
    files = {"attachments/look.svg": SVG_PROBE, "attachments/page.html": PROBE}
    seed_transcript(ui.routine_dir("uir"), [
        {"type": "header", "run_id": f"uir:{TS}"},
        {"type": "user_injection", "payload": {"text": "what do these do?",
                                               "attachments": list(files)}}], ts=TS)
    _attach(ui, {rel: text.encode() for rel, text in files.items()})
    ui_page.goto(f"{ui.url}/#/run/uir:{TS}")
    thumb = ui_page.locator(".att-thumb")
    expect(thumb).to_have_attribute("src", re.compile(r"^blob:"))
    page_file = ui_page.locator(".att-file", has_text="page.html")
    for opener, found in ((thumb, "storage:blocked"),
                          (page_file, "storage:blocked | api:blocked")):
        with ui_page.expect_popup() as popup:
            opener.click()
        assert what_it_read(popup.value) == found
        popup.value.close()


def test_redacted_output_is_shown_as_recorded_and_no_other_copy_is_fetched(ui, ui_page):
    """The engine took the secret out before it wrote the record. The page shows the mark that stands
    there, and opening everything asks the daemon for no fuller copy of what was captured."""
    seed_transcript(ui.routine_dir("uir"), [
        {"type": "header", "run_id": f"uir:{TS}"},
        action(1, {"name": "fetch"}),
        observation(1, {"kind": "util", "name": "fetch", "exit": 0,
                        "stdout": f"token={REDACTED} accepted",
                        "full_output": {"stdout": ".util_outputs/fetch-1.txt",
                                        "stdout_chars": 90000}})], ts=TS)
    asked = watch_requests(ui_page, re.compile("util_outputs"))
    ui_page.goto(f"{ui.url}/#/run/uir:{TS}")
    turn = ui_page.locator('.turn[data-turn="1"]')
    expect(turn).to_be_visible()
    ui_page.wait_for_load_state("networkidle")
    turn.evaluate("el => { for (const d of el.querySelectorAll('details')) d.open = true; }")
    expect(turn.locator(".obs")).to_contain_text(f"token={REDACTED} accepted")
    expect(turn.locator(".obs")).to_contain_text("[full output saved]")
    round_trip(ui_page)
    assert asked == []
