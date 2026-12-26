"""A browser notification for an open decision, while a console tab is open: raised once, by the
page or by its worker, and a click on it reaches the decision whatever windows are open."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

from ui_helpers import round_trip

#: A granted Notification API whose constructor either works or, as on a phone, refuses.
STUB = """(() => {
  window.__shown = [];
  class FakeNotification {
    constructor(title, options) {
      if (%(throws)s) throw new TypeError("Failed to construct 'Notification': Illegal constructor.");
      window.__shown.push({ via: "page", title, ...options });
    }
    close() {}
  }
  FakeNotification.permission = "granted";
  FakeNotification.requestPermission = () => Promise.resolve("granted");
  window.Notification = FakeNotification;
  ServiceWorkerContainer.prototype.getRegistration = async () => ({
    showNotification: async (title, options) => {
      window.__shown.push({ via: "worker", title, ...options });
    },
  });
  localStorage.setItem("rsched_notify", "on");
})()"""


@pytest.mark.parametrize("via", ["page", "worker"])
def test_an_open_decision_notifies_once(ui, ui_page, via):
    """The page raises it, or the worker where the page may not, with the address its click opens.
    What was shown is remembered, so a reload does not raise it again."""
    ui.seed_question("uir", "q-ship", "Ship it?")
    ui_page.add_init_script(STUB % {"throws": "true" if via == "worker" else "false"})
    ui_page.goto(f"{ui.url}/#/help")
    expect(ui_page.locator("#q-badge")).to_have_text("1")
    ui_page.wait_for_function("window.__shown.length > 0")
    [shown] = ui_page.evaluate("window.__shown")
    assert shown["via"] == via
    assert shown["title"] == "decision needed · uir"
    assert shown["body"] == "Ship it?" and shown["tag"] == "rsched-q-ship"
    if via == "worker":
        assert shown["data"] == {"url": "/#/questions"}
    seen = ui_page.evaluate("localStorage.getItem('rsched_notify_seen')")
    assert json.loads(seen) == ["q-ship"]

    ui_page.reload()
    expect(ui_page.locator("#q-badge")).to_have_text("1")
    round_trip(ui_page)
    assert ui_page.evaluate("window.__shown") == []


#: The service worker's own script against stub windows, and what a click made it do.
CLICK = """async ({ controlled, uncontrolled, navigateFails }) => {
  const src = await (await fetch('/sw.js')).text();
  const calls = [];
  const win = (name, isControlled) => ({
    focus: async () => { calls.push(`focus ${name}`); },
    navigate: async (url) => {
      if (!isControlled || navigateFails) throw new TypeError(`${name} is not controlled`);
      calls.push(`navigate ${name} ${url}`);
    },
  });
  const handlers = {};
  const self = {
    addEventListener: (type, fn) => { handlers[type] = fn; },
    clients: {
      matchAll: async (opts) => [
        ...(controlled ? [win('controlled', true)] : []),
        ...(uncontrolled && opts.includeUncontrolled ? [win('uncontrolled', false)] : []),
      ],
      openWindow: async (url) => { calls.push(`open ${url}`); },
      claim: async () => {},
    },
    registration: {},
    skipWaiting: () => {},
  };
  new Function('self', src)(self);
  let pending;
  handlers.notificationclick({ notification: { close() {}, data: { url: '/#/questions' } },
                               waitUntil: (p) => { pending = p; } });
  try { await pending; } catch (err) { calls.push(`rejected ${err.message}`); }
  return calls;
}"""


@pytest.mark.parametrize(("windows", "does"), [
    ({"controlled": True, "uncontrolled": True, "navigateFails": False},
     ["focus controlled", "navigate controlled /#/questions"]),
    ({"controlled": False, "uncontrolled": True, "navigateFails": False},
     ["open /#/questions"]),
    ({"controlled": True, "uncontrolled": False, "navigateFails": True},
     ["focus controlled", "open /#/questions"]),
], ids=["a-window-it-controls", "only-a-foreign-window", "a-window-that-refuses"])
def test_a_click_lands_on_the_decisions(ui, ui_page, windows, does):
    """A worker may navigate only a window it controls, so with any other it opens one of its own: a
    click that did nothing would lose the decision."""
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    assert ui_page.evaluate(CLICK, windows) == does
