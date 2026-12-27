"""A live artifact is drawn in the chat and is not this console: it runs in a sandboxed frame that
reaches nothing of the operator's, a ```live fence becomes such a frame, and one that cannot be
drawn says why beside its source."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

from artifacts_on_page import EXPORTER, PROBE, what_it_read
from conversation_page import HEADER, finish_event, seed_transcript
from ui_helpers import start_conversation

ASK = "Draw me the two options."

FENCE_REPLY = "Here are the two options.\n\n```live\ngraph TD; A-->B;\n```\n"


def _reply(ui, page, summary: str, *, writes: dict[str, str] | None = None) -> None:
    """An open conversation whose reply says `summary`, after writing these files."""
    _slug, home = start_conversation(ui, page, ASK)
    events: list[dict] = [HEADER]
    for rel, text in (writes or {}).items():
        path = home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        events += [{"type": "assistant_action", "turn": 1,
                    "payload": {"kind": "write_file", "say": "drawing", "path": rel}},
                   {"type": "observation", "turn": 1,
                    "payload": {"kind": "write_file", "path": rel, "bytes": 99}}]
    seed_transcript(home, [*events, finish_event(summary)])
    page.reload()


def test_a_live_artifact_cannot_read_the_token_or_call_the_api(ui, ui_page):
    """Its script runs, for that is what it is for, in an origin of its own: the console's storage
    is closed to it and the daemon does not answer it. The sandbox attribute is the whole of that
    wall."""
    _reply(ui, ui_page, "Two options, drawn.", writes={"artifacts/options.live.html": PROBE})
    frame = ui_page.locator("iframe.live-frame")
    expect(frame).to_have_count(1)
    assert what_it_read(ui_page) == "storage:blocked | api:blocked"
    expect(frame).to_have_attribute("sandbox", "allow-scripts allow-downloads")


def test_a_live_document_may_save_a_file_and_a_drawn_fence_may_not(ui, ui_page):
    """A document a run authored hands the reader's work back; a fence is a spec the console drew
    for them, holding nothing of theirs, so a reply cannot make the browser save a file."""
    _reply(ui, ui_page, "Here it is.", writes={"artifacts/exporter.live.html": EXPORTER})
    with ui_page.expect_download() as got:
        ui_page.frame_locator("iframe.live-frame").locator("#save").click()
    assert got.value.suggested_filename == "session.txt"

    _reply(ui, ui_page, FENCE_REPLY)
    expect(ui_page.locator(".msg.assistant iframe.live-frame")).to_have_attribute(
        "sandbox", "allow-scripts")


def test_a_live_fence_in_a_reply_becomes_a_frame_and_not_a_code_block(ui, ui_page):
    """The diagram and not its source: the frame holds what the served renderer drew, which an
    error card could otherwise hide. That renderer is somebody else's code, so the frame alone
    loads it, never the console's own page."""
    loaded_by_the_console = []
    ui_page.on("request", lambda r: loaded_by_the_console.append(r.frame == ui_page.main_frame)
               if "/vendor/" in r.url else None)
    _reply(ui, ui_page, FENCE_REPLY)

    body = ui_page.locator(".msg.assistant .msg-body")
    expect(body).to_have_count(1)
    expect(body.locator("iframe.live-frame")).to_have_count(1)
    expect(body.locator("pre")).to_have_count(0)
    expect(body).not_to_contain_text("graph TD")
    frame = ui_page.frame_locator("iframe.live-frame")
    expect(frame.locator("#o svg")).to_have_count(1)
    assert loaded_by_the_console, "no served library was asked for, so this proves nothing"
    assert not any(loaded_by_the_console)
    expect(ui_page.locator(".live-card.live-error")).to_have_count(0)


def test_an_unserved_vendored_library_renders_the_error_card_with_the_source(ui, ui_page):
    """An empty box reads like a drawing nobody made. The card names the failure and shows the
    source."""
    ui_page.route("**/vendor/**", lambda route: route.abort())
    _reply(ui, ui_page, FENCE_REPLY)

    card = ui_page.locator(".live-card.live-error")
    expect(card).to_have_count(1)
    expect(card.locator(".live-why")).to_have_count(1)
    expect(card.locator(".live-why")).to_contain_text("not rendered")
    expect(card.locator(".live-src")).to_have_count(1)
    expect(card.locator(".live-src")).to_contain_text("graph TD")


def test_an_ordinary_code_fence_is_still_a_code_block(ui, ui_page):
    """The language alone decides, so every other fence reads as it was written."""
    _reply(ui, ui_page, "Run this:\n\n```sh\nrsched status\n```\n")

    body = ui_page.locator(".msg.assistant .msg-body")
    expect(body.locator("pre")).to_have_count(1)
    expect(body.locator("iframe.live-frame")).to_have_count(0)
    expect(body.locator("pre .copy-fence")).to_have_count(1)


CHART = json.dumps({"$schema": "https://vega.github.io/schema/vega-lite/v6.json",
                    "data": {"values": [{"k": "a", "v": 3}, {"k": "b", "v": 5}]},
                    "mark": "bar", "encoding": {"x": {"field": "k", "type": "nominal"},
                                                "y": {"field": "v", "type": "quantitative"}}})
GRAPH = json.dumps({"elements": [{"data": {"id": "a"}}, {"data": {"id": "b"}},
                                 {"data": {"id": "ab", "source": "a", "target": "b"}}]})


@pytest.mark.parametrize(("body", "drawn"), [
    (CHART, "#o svg .mark-rect path"),        # vega's own bar marks, as SVG
    (GRAPH, "#o canvas"),                     # cytoscape's layers
])
def test_a_chart_or_a_graph_fence_is_drawn_by_its_own_vendored_renderer(ui, ui_page, body, drawn):
    """A Vega-Lite spec is a chart and an `elements` object a graph, and neither is handed to the
    diagram renderer as text."""
    _reply(ui, ui_page, f"Here it is.\n\n```live\n{body}\n```\n")
    frame = ui_page.frame_locator(".msg.assistant iframe.live-frame")
    expect(frame.locator(drawn).first).to_be_attached()
    expect(ui_page.locator(".live-card.live-error")).to_have_count(0)


def test_a_json_body_that_is_neither_chart_nor_graph_names_what_it_should_be(ui, ui_page):
    """The writer is a model, and mends what it is told."""
    _reply(ui, ui_page, 'Here.\n\n```live\n{"nodes": [1, 2]}\n```\n')
    card = ui_page.locator(".live-card.live-error")
    expect(card.locator(".live-why")).to_contain_text("Vega-Lite")
    expect(card.locator(".live-src")).to_contain_text('"nodes"')
