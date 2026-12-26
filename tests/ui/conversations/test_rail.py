"""The conversation's right rail: its sections fold and stay folded, work where the browser refuses
storage, and it carries no section a conversation has no use for. What waits on the person wears one
colour, in the list and in the chat."""

from __future__ import annotations

import json
import re
import socket

from playwright.sync_api import expect

from conversation_page import HEADER, seed_transcript
from ui_helpers import start_conversation

ASK = "Drive a browser for me."

# a 1x1 transparent PNG, byte-for-byte
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d4944415478da63f8ffff3f0300050001a5f645400000000049454e44ae426082")


def _write_handle(conv_dir, *, port: int, pid: int = 999_999_999) -> None:
    state = conv_dir / "state"
    state.mkdir(exist_ok=True)
    (state / "browser-view.png").write_bytes(PNG)
    (state / "browser-session.json").write_text(json.dumps({
        "cdp": f"http://127.0.0.1:{port}", "host": "127.0.0.1", "port": port,
        "pid": pid, "url": "https://example.com", "name": "default",
        "view": "state/browser-view.png", "started": 1754700000.0}), encoding="utf-8")


def test_the_rail_grows_no_browser_section_even_with_a_live_session(ui, ui_page):
    """A live session leaves its handle and its picture in the conversation's folder, and neither
    brings a preview back; the sections people use stay."""
    _slug, conv_dir = start_conversation(ui, ui_page, ASK)
    srv = socket.socket()
    try:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        _write_handle(conv_dir, port=srv.getsockname()[1])
        ui_page.reload()

        expect(ui_page.locator(".conv-view .rail-cap", has_text="browser")).to_have_count(0)
        for gone in (".browser-sess", ".browser-line", ".browser-shot"):
            expect(ui_page.locator(gone)).to_have_count(0)
        # the sections people do use are still there, so this removed one thing and not the rail
        expect(ui_page.locator(".conv-view .rail-cap", has_text="phases").first).to_be_visible()
        expect(ui_page.locator(".conv-view .rail-cap", has_text="artifacts")).to_be_visible()
    finally:
        srv.close()


def test_a_refused_cancel_is_an_error_toast(ui, ui_page):
    """A refusal looks like a failure: in the toast of a success, a cancel that did nothing reads as
    one that worked."""
    slug, _conv_dir = start_conversation(ui, ui_page, ASK)
    row = [{"taskid": "t1", "state": "running", "label": "crawl the archive", "summary": ""}]
    ui_page.route(f"**/api/conversations/{slug}/background", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps(row)))
    ui_page.route(f"**/api/conversations/{slug}/background/t1/cancel", lambda route: route.fulfill(
        status=409, content_type="application/json", body='{"detail": "the task already ended"}'))
    ui_page.reload()

    ui_page.locator(".bg-tasks .bg-cancel").click()
    expect(ui_page.locator("#toast.err:not([hidden])")).to_contain_text("the task already ended")


def test_rail_sections_collapse_and_persist(ui, ui_page):
    """A caption folds its own section alone, the choice survives a reload, and its key is shared
    with the run page, which has the same rail."""
    start_conversation(ui, ui_page, ASK)
    cap = ui_page.locator(".conv-view .rail-cap", has_text="phases").first
    graph = ui_page.locator(".phasegraph")
    expect(graph).to_be_visible()

    cap.click()
    expect(graph).to_be_hidden()
    assert ui_page.evaluate("localStorage.getItem('rail:phases')") == "closed"

    ui_page.reload()
    expect(ui_page.locator(".phasegraph")).to_be_hidden()

    ui_page.locator(".conv-view .rail-cap", has_text="phases").first.click()
    expect(ui_page.locator(".phasegraph")).to_be_visible()
    assert ui_page.evaluate("localStorage.getItem('rail:phases')") == "open"


def test_a_conversation_has_no_goal_panel_and_no_compression_dial(ui, ui_page):
    """A conversation's spine is the plan it writes itself, so it has no finish line; and lossless
    compression is the engine's behaviour, not a setting."""
    start_conversation(ui, ui_page, ASK)
    expect(ui_page.locator(".conv-view .rail-cap", has_text="phases").first).to_be_visible()
    expect(ui_page.locator('.conv-view .rail-cap[data-rail="goal"]')).to_have_count(0)
    expect(ui_page.get_by_label("Output compression", exact=True)).to_have_count(0)


def test_the_rail_renders_where_this_browser_refuses_storage(ui, ui_page):
    """Storage can THROW, in a private window or with site data blocked. The fold is then kept in
    memory: a refused read must not take the page down."""
    ui_page.add_init_script("""(() => {
      const get = Storage.prototype.getItem, set = Storage.prototype.setItem;
      const refuse = (k) => String(k).startsWith("rail:");
      Storage.prototype.getItem = function (k) {
        if (refuse(k)) throw new DOMException("refused", "SecurityError");
        return get.call(this, k);
      };
      Storage.prototype.setItem = function (k, v) {
        if (refuse(k)) throw new DOMException("refused", "SecurityError");
        return set.call(this, k, v);
      };
    })()""")
    ui.seed_run("uir", "20260714-070000", "finished", summary="done")
    ui_page.goto(f"{ui.url}/#/run/uir:20260714-070000")
    cap = ui_page.locator(".rail-cap").first
    expect(cap).to_be_visible()
    cap.click()                                   # the fold still works, held in memory
    expect(cap).to_have_class(re.compile(r"\bclosed\b"))


def _computed(page, prop: str, value: str) -> str:
    """What `prop: value` computes to in the page's current theme."""
    return page.evaluate("""([prop, value]) => { const p = document.createElement("span");
      p.style.setProperty(prop, value); document.body.append(p);
      const c = getComputedStyle(p).getPropertyValue(prop); p.remove(); return c; }""",
                         [prop, value])


def test_a_conversation_waiting_on_you_wears_the_summons_colour(ui, ui_page):
    """One colour means that something waits on a person: in any other, a conversation that needs
    you looks like one that is merely paused."""
    slug, conv_dir = start_conversation(ui, ui_page, ASK)
    question = {"qid": "q-1", "mode": "blocking", "question": "Option A or option B?",
                "options": ["A", "B"], "type": "text", "asked": "20260827-100000"}
    seed_transcript(conv_dir, [HEADER, {"type": "question", "turn": 1, "payload": question}],
                    state="waiting_user", question=question)
    ui_page.reload()

    dot = ui_page.locator(f'.conv-item[href$="/{slug}"] .dot')
    bubble = ui_page.locator(".msg.question-msg")
    expect(dot).to_have_class("dot waiting_user")
    expect(bubble).to_be_visible()
    assert (dot.evaluate("e => getComputedStyle(e).backgroundColor")
            == _computed(ui_page, "background-color", "var(--summons)"))
    assert (bubble.evaluate("e => getComputedStyle(e).backgroundColor")
            == _computed(ui_page, "background-color", "var(--summons-dim)"))


def test_the_default_route_loads_where_this_browser_refuses_session_storage(ui, ui_page):
    """The landing page touches session storage for the admin switch and a fork's prefill, and
    merely READING a refused one throws. The page loads and the switch still arms, for the page's
    life."""
    ui_page.add_init_script("""(() => {
      Object.defineProperty(window, "sessionStorage", {
        configurable: true,
        get() { throw new DOMException("refused", "SecurityError"); } });
    })()""")
    ui_page.goto(f"{ui.url}/#/")
    expect(ui_page.locator(".conv-new textarea")).to_be_visible()
    admin = ui_page.locator(".conv-new button", has_text="admin")
    admin.click()
    dialog = ui_page.get_by_role("dialog")
    dialog.locator("input").fill("adm1n")
    dialog.get_by_role("button", name="ok").click()
    expect(admin).to_have_class(re.compile(r"\barmed\b"))
