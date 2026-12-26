"""A transcript drawn by itself: the console's own renderer on a page of its own, fed the events a
test names, for the rows whose look and words need no run behind them."""

from __future__ import annotations

import base64

from playwright.sync_api import expect

#: The smallest picture there is, one pixel.
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6"
                       "kgAAAABJRU5ErkJggg==")

STAMP = "2026-07-15T12:00:{:02}+00:00"

#: `opts` are the renderer's own, but for what no JSON can hold: `live` answers its `isLive()`,
#: `files` is the address its file links are made from.
_MOUNT = """async ({ box, events, opts }) => {
  const { createTranscript } = await import('/static/components/transcript/transcript.js');
  const host = document.createElement('div');
  host.id = box;
  document.body.append(host);
  const { live, files, ...rest } = opts;
  const t = createTranscript(host, { ...rest, isLive: () => live,
    ...(files ? { fileUrl: (rel) => files + encodeURIComponent(rel) } : {}) });
  (window.transcripts ??= {})[box] = t;
  for (const ev of events) t.add(ev);
}"""


def action(turn: int, payload: dict | None = None, **event) -> dict:
    """One action of a turn; a plain util call where the row under test is its result's."""
    return {"type": "assistant_action", "turn": turn, "ts": STAMP.format(0),
            "payload": {"kind": "util", "name": "example", "say": "a fixture turn",
                        **(payload or {})}, **event}


def observation(turn: int, payload: dict) -> dict:
    return {"type": "observation", "turn": turn, "ts": STAMP.format(1), "payload": payload}


def results(*payloads: dict) -> list[dict]:
    """A turn per payload, each with that result."""
    return [ev for turn, payload in enumerate(payloads, start=1)
            for ev in (action(turn), observation(turn, payload))]


def mount(ui, page, events: list[dict], *, box: str = "rows", live: bool = True, **opts):
    """Draw `events` in a box of its own and return the box. A second box joins the same page."""
    if not page.url.startswith(ui.url):
        page.goto(f"{ui.url}/#/help")
        page.wait_for_selector("#view h1")
    page.evaluate(_MOUNT, {"box": box, "events": events, "opts": {"live": live, **opts}})
    drawn = page.locator(f"#{box}")
    expect(drawn.locator("> .transcript")).to_have_count(1)
    return drawn


def add(page, event: dict, *, box: str = "rows") -> None:
    """One more event for a mounted transcript."""
    page.evaluate("([box, ev]) => window.transcripts[box].add(ev)", [box, event])
