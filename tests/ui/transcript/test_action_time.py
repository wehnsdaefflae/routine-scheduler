"""A running action shows how long it has taken against the limit the engine puts on it, and the
control that stops that one call; both end with the call."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from transcript_page import action, add, mount, observation
from ui_helpers import elapse

SHELL = {"kind": "shell", "command": "sleep 60"}

#: A mounted transcript whose cancel is accepted, or refused with a reason.
_MOUNT_CANCELLABLE = """async ({ box, live, refusal, ev }) => {
  const { createTranscript } = await import('/static/components/transcript/transcript.js');
  const host = document.createElement('div');
  host.id = box;
  document.body.append(host);
  window.cancelled = [];
  const t = createTranscript(host, { isLive: () => live, cancelAction: async (turn) => {
    window.cancelled.push(turn);
    if (refusal) throw new Error(refusal);
  } });
  (window.transcripts ??= {})[box] = t;
  t.add({ ...ev, ts: new Date().toISOString() });
}"""


def _cancellable(ui, page, payload: dict = SHELL, *, turn: int = 7, box: str = "rows",
                 live: bool = True, refusal: str = ""):
    if not page.url.startswith(ui.url):
        page.goto(f"{ui.url}/#/help")
        page.wait_for_selector("#view h1")
    page.evaluate(_MOUNT_CANCELLABLE, {"box": box, "live": live, "refusal": refusal,
                                       "ev": action(turn, payload)})
    row = page.locator(f"#{box}")
    expect(row.locator(".action-time")).to_have_count(1)
    return row


def _now(page) -> str:
    return page.evaluate("new Date().toISOString()")


def _serve_limits(page, limits: dict) -> None:
    """The daemon's own status with other limits in it."""
    def patched(route):
        response = route.fetch()
        route.fulfill(response=response, json={**response.json(), "action_limits": limits})

    page.route("**/api/status", patched)


def test_a_row_is_measured_against_the_limit_the_engine_applies(ui, ui_page):
    """The limits are served, because a copy in the page would go stale and still look right. An
    action that names its own is measured against that, and a kind the daemon does not name has none,
    which the row says."""
    _serve_limits(ui_page, {"shell": 300, "wait": 42})
    rows = mount(ui, ui_page, [
        action(1, SHELL), action(2, {"kind": "wait", "all": True}),
        action(3, {**SHELL, "timeout_s": 900}), action(4)]).locator(".action-time")
    for i, limit in enumerate(("5m 0s operation limit", "42s operation limit",
                               "15m 0s operation limit", "no fixed action deadline")):
        expect(rows.nth(i)).to_contain_text(limit)
    assert rows.nth(0).locator("progress").evaluate("bar => bar.max") == 300


def test_the_clock_runs_until_the_result_lands(ui, ui_page):
    """Its bar grows with the time that passes, and the result stops both."""
    ui_page.clock.install()
    row = _cancellable(ui, ui_page, {**SHELL, "timeout_s": 10})
    time = row.locator(".action-time")
    expect(time).to_have_class("action-time faint small running")
    expect(time).to_contain_text("10s operation limit")
    elapse(ui_page, 2_000)
    assert time.locator("progress").evaluate("bar => bar.value") >= 2
    add(ui_page, {**observation(7, {"kind": "shell", "exit": 0}), "ts": _now(ui_page)})
    expect(time).to_contain_text("completed")
    expect(time).to_have_class("action-time faint small")
    stopped = time.text_content()
    elapse(ui_page, 5_000)
    assert time.text_content() == stopped


def test_a_replayed_action_shows_the_time_it_took(ui, ui_page):
    """Read from the two records and not from when the page was opened, and it does not move."""
    ui_page.clock.install()
    done = {**observation(1, {"kind": "util", "exit": 0}), "ts": "2026-07-15T12:00:05+00:00"}
    time = mount(ui, ui_page, [action(1), done]).locator(".action-time")
    expect(time).to_contain_text("completed · 5s elapsed · 5m 0s operation limit")
    expect(time).to_have_class("action-time faint small")
    assert time.locator("progress").evaluate("bar => bar.value") == 5
    elapse(ui_page, 5_000)
    expect(time).to_contain_text("completed · 5s elapsed")


def test_a_chats_fold_of_work_shows_the_same_clock(ui, ui_page):
    """The conversation mounts the same rows, so a file read has no deadline there either."""
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.wait_for_selector("#view h1")
    ui_page.evaluate("""async (ev) => {
      const {createChat} = await import('/static/views/conversations/chat.js');
      const box = document.createElement('div'); box.id = 'chat'; document.body.append(box);
      createChat(box, {isLive: () => true}).add(ev);
      box.querySelector('.work-fold').open = true;
    }""", action(1, {"kind": "read_file", "path": "note.md"}))
    expect(ui_page.locator("#chat .action-time")).to_contain_text("no fixed action deadline")


def test_a_running_call_is_stopped_from_its_row(ui, ui_page):
    """The control names the call and says that the run goes on, and it sends the turn, so that it
    can never land on the next call. Sent is not stopped: the row says that it is on its way, through
    every redraw, until the call's end replaces the line."""
    ui_page.clock.install()
    row = _cancellable(ui, ui_page)
    cancel, label = row.locator(".action-cancel"), row.locator(".action-time-label")
    expect(cancel).to_have_attribute(
        "title", "Stop this shell call (turn 7). The run itself carries on.")
    cancel.click()
    expect(label).to_contain_text("cancel sent for turn 7")
    expect(cancel).to_be_hidden()
    assert ui_page.evaluate("window.cancelled") == [7]
    elapse(ui_page, 1_000)
    expect(label).to_contain_text("cancel sent for turn 7")
    expect(label).to_contain_text("elapsed")
    add(ui_page, observation(7, {"kind": "shell", "exit": 125}))
    expect(label).to_contain_text("completed")
    expect(label).not_to_contain_text("cancel sent")


def test_a_refused_cancel_keeps_its_reason_and_its_control(ui, ui_page):
    """A row that looked stopped would have a person watch a call they believe is over. The reason
    outlives the redraws, and the call can be stopped again."""
    ui_page.clock.install()
    row = _cancellable(ui, ui_page, refusal="run is not active; nothing to cancel")
    cancel, label = row.locator(".action-cancel"), row.locator(".action-time-label")
    cancel.click()
    said = "cancel failed: run is not active; nothing to cancel"
    expect(label).to_contain_text(said)
    elapse(ui_page, 1_000)
    expect(label).to_contain_text(said)
    expect(label).to_contain_text("elapsed")
    expect(cancel).to_be_visible()
    expect(cancel).to_be_enabled()


def test_the_control_goes_when_the_call_ends(ui, ui_page):
    """Its turn is past, and a cancel for it would do nothing."""
    row = _cancellable(ui, ui_page)
    expect(row.locator(".action-cancel")).to_be_visible()
    add(ui_page, observation(7, {"kind": "shell", "exit": 0}))
    expect(row.locator(".action-cancel")).to_be_hidden()


@pytest.mark.parametrize("why", ["not live", "no process", "no handler"])
def test_no_control_is_built_where_there_is_no_call_to_stop(ui, ui_page, why):
    """Absent and not hidden: a hidden button is still in the page, and one change away from offering
    a cancel for a turn that has long passed."""
    if why == "no handler":
        row = mount(ui, ui_page, [action(7, SHELL)])
    else:
        payload = {"kind": "read_file", "path": "note.md"} if why == "no process" else SHELL
        row = _cancellable(ui, ui_page, payload, live=why != "not live")
    expect(row.locator(".action-time")).to_have_count(1)
    expect(row.locator(".action-cancel")).to_have_count(0)
