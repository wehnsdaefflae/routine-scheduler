"""A live artifact renders inline in the chat and is NOT this console: its frame runs in an
opaque origin, so the document a run wrote cannot read the operator's token out of localStorage
and cannot call the API with it, a ```live fence becomes that frame instead of a code block, and
a vendored library that is not served produces the error card with the source rather than a blank
box that reads like a drawing nobody made.
"""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json
from ui_helpers import TOKEN, start_conversation, until

ASK = "Draw me the two options."

#: A `.live.html` document that TRIES what the sandbox must refuse, and reports what it got. A
#: same-origin frame would read the token and the API's own JSON; an opaque one gets neither.
PROBE = """<!doctype html><meta charset="utf-8"><title>probe</title>
<body><p id="out">pending</p><script>
var said = [];
try { said.push("storage:" + (localStorage.getItem('rsched_token') || 'empty')); }
catch (e) { said.push("storage:blocked"); }
fetch('/api/status').then(function (r) { return r.text(); })
  .then(function (t) { said.push("api:" + t.slice(0, 40)); })
  .catch(function (e) { said.push("api:blocked"); })
  .then(function () { document.getElementById('out').textContent = said.join(' | '); });
</script>"""

FENCE_REPLY = "Here are the two options.\n\n```live\ngraph TD; A-->B;\n```\n"


def _events(summary: str, *, writes: tuple[str, ...] = ()) -> list[dict]:
    """A finished conversation turn: the reply, plus one observation per file it wrote."""
    events: list[dict] = [{"type": "header", "run_id": "X", "routine": "X", "depth": 0}]
    for rel in writes:
        events.append({"type": "assistant_action", "turn": 1,
                       "payload": {"kind": "write_file", "say": "drawing", "path": rel}})
        events.append({"type": "observation", "turn": 1,
                       "payload": {"kind": "write_file", "path": rel, "bytes": 99}})
    events.append({"type": "finish", "turns": 1, "usage_total": {"in": 9, "out": 2},
                   "payload": {"status": "ok", "summary": summary}})
    return events


def _run(conv_dir, events, ts="20260827-100000") -> None:
    run_dir = conv_dir / "runs" / ts
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "transcript.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    atomic_write_json(run_dir / "status.json", {"state": "finished", "turn": 1})


def _what_the_frame_read(page) -> list[str]:
    """The probe's verdict, from whichever frame of the page it ran in."""
    found: list[str] = []

    def ran() -> bool:
        found.clear()
        for frame in page.frames:
            try:
                text = frame.evaluate(
                    "() => document.getElementById('out')?.textContent || ''")
            except PlaywrightError:      # a frame mid-navigation has nothing to say yet
                continue
            if text and text != "pending":
                found.append(text)
        return bool(found)

    until(ran, what="the live artifact's own script", page=page)
    return found


def test_a_live_artifact_cannot_read_the_token_or_call_the_api(ui, ui_page):
    """The design's own requirement — "a browser test proving the iframe cannot read
    localStorage or call the API". Proved RED by removing the `sandbox` attribute from
    `frameCard` in static/components/files/live-frame.js: the probe then reports
    `storage:ui-test-token` and the API's JSON, and both assertions below fail.
    """
    _slug, conv_dir = start_conversation(ui, ui_page, ASK)
    rel = "artifacts/options.live.html"
    (conv_dir / rel).parent.mkdir(parents=True, exist_ok=True)
    (conv_dir / rel).write_text(PROBE, encoding="utf-8")
    _run(conv_dir, _events("Two options, drawn.", writes=(rel,)))
    ui_page.reload()

    frame = ui_page.locator("iframe.live-frame")
    expect(frame).to_have_count(1)                        # never vacuous

    # The BEHAVIOUR first, so a neutered sandbox reds on what the frame could actually read
    # rather than on the attribute that was supposed to stop it.
    said = _what_the_frame_read(ui_page)
    assert said, "the live artifact's script never ran — the frame is not rendering at all"
    joined = " ".join(said)
    assert TOKEN not in joined, "a live artifact read the operator's token"
    assert "storage:blocked" in joined, said
    assert "api:blocked" in joined, said
    assert frame.get_attribute("sandbox") == "allow-scripts", (
        "the frame's sandbox is the whole security property of a live artifact")


def test_a_live_fence_in_a_reply_becomes_a_frame_and_not_a_code_block(ui, ui_page):
    """```live is the other form the design names. The fence must leave the code path
    entirely — a diagram source shown as text is the defect this renders away.
    """
    _slug, conv_dir = start_conversation(ui, ui_page, ASK)
    _run(conv_dir, _events(FENCE_REPLY))
    ui_page.reload()

    body = ui_page.locator(".msg.assistant .msg-body")
    expect(body).to_have_count(1)
    expect(body.locator("iframe.live-frame")).to_have_count(1)
    expect(body.locator("pre")).to_have_count(0)
    # the fence's own words are inside the frame, not in the bubble's text
    expect(body).not_to_contain_text("graph TD")

    # and the VENDORED renderer really drew it: the frame's document holds the compiled SVG,
    # which is the one claim an error card could otherwise hide.
    frame = ui_page.frame_locator("iframe.live-frame")
    expect(frame.locator("#o svg")).to_have_count(1)
    expect(ui_page.locator(".live-card.live-error")).to_have_count(0)


def test_an_unserved_vendored_library_renders_the_error_card_with_the_source(ui, ui_page):
    """Nothing may render as if a library were there. With the vendored bundle unreachable the
    frame reports its failure and the card names it and shows the diagram source.
    """
    ui_page.route("**/vendor/**", lambda route: route.abort())
    _slug, conv_dir = start_conversation(ui, ui_page, ASK)
    _run(conv_dir, _events(FENCE_REPLY))
    ui_page.reload()

    card = ui_page.locator(".live-card.live-error")
    expect(card).to_have_count(1)
    expect(card.locator(".live-why")).to_have_count(1)
    expect(card.locator(".live-why")).to_contain_text("not rendered")
    expect(card.locator(".live-src")).to_have_count(1)
    expect(card.locator(".live-src")).to_contain_text("graph TD")


def test_an_ordinary_code_fence_is_still_a_code_block(ui, ui_page):
    """Rendering is always on, so the guard that keeps it harmless is the LANGUAGE: every other
    fence in every old transcript must still read exactly as it did.
    """
    _slug, conv_dir = start_conversation(ui, ui_page, ASK)
    _run(conv_dir, _events("Run this:\n\n```sh\nrsched status\n```\n"))
    ui_page.reload()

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
    """A Vega-Lite spec is a chart and an `elements` object a laid-out graph, each drawn in the
    same sandboxed frame by the renderer it names — never handed to Mermaid as text."""
    _slug, conv_dir = start_conversation(ui, ui_page, ASK)
    _run(conv_dir, _events(f"Here it is.\n\n```live\n{body}\n```\n"))
    ui_page.reload()
    frame = ui_page.frame_locator(".msg.assistant iframe.live-frame")
    expect(frame.locator(drawn).first).to_be_attached()
    expect(ui_page.locator(".live-card.live-error")).to_have_count(0)


def test_a_json_body_that_is_neither_chart_nor_graph_names_what_it_should_be(ui, ui_page):
    _slug, conv_dir = start_conversation(ui, ui_page, ASK)
    _run(conv_dir, _events('Here.\n\n```live\n{"nodes": [1, 2]}\n```\n'))
    ui_page.reload()
    card = ui_page.locator(".live-card.live-error")
    expect(card.locator(".live-why")).to_contain_text("Vega-Lite")
    expect(card.locator(".live-src")).to_contain_text('"nodes"')
