"""The LLM activity dock while a call is RETRYING — F655, operator-reported."""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import hold_requests, release, until

STATES = ("running", "retrying", "done", "error")


def _open_dock(page, url):
    page.set_viewport_size({"width": 1400, "height": 900})
    page.goto(f"{url}/#/routines")
    expect(page.locator(".lt-pill")).to_be_visible()
    page.locator(".lt-pill").click()          # open the panel (the pill hides itself)


def _fire(page, events):
    page.evaluate(
        """(evs) => { for (const d of evs)
             window.dispatchEvent(new CustomEvent("rsched-bus", { detail: d })); }""", events)


def _task(id, status, **extra):
    return {"event": "llm_task", "id": id, "status": status, "endpoint": "claude-proxy",
            "model": "claude-opus-5", "purpose": f"turn {id}", **extra}


def test_a_retrying_call_says_which_attempt_and_what_ended_the_last_one(ui, ui_page):
    _open_dock(ui_page, ui.url)
    _fire(ui_page, [_task("7", "retrying", phase="attempt", attempt=2, tries=3,
                          retry_in=1.0,
                          after="claude-proxy: read timeout after 600s (connected, but no "
                                "reply within the bound)")])
    row = ui_page.locator(".lt-task").first
    expect(row).to_contain_text("attempt 2 of 3")
    expect(row).to_contain_text("read timeout after 600s")
    # it is still IN FLIGHT: the pill counts it, because it is the thing holding the run up
    expect(ui_page.locator(".lt-head-n")).to_have_text("1 running")


def test_a_first_attempt_adds_no_noise(ui, ui_page):
    """Attempt 1 is just a call. The note appears only once a retry has happened, so an
    ordinary call's row is unchanged."""
    _open_dock(ui_page, ui.url)
    _fire(ui_page, [_task("1", "running", phase="started", attempt=1, tries=3)])
    expect(ui_page.locator(".lt-task").first).to_contain_text("turn 1")
    expect(ui_page.locator(".lt-attempt")).to_have_count(0)


def test_retrying_is_painted_as_its_own_state(ui, ui_page):
    """Four states, four inks — and `retrying` is not the `running` one, which is the whole
    point: a retrying call must not look like a healthy call that is thinking."""
    _open_dock(ui_page, ui.url)
    _fire(ui_page, [
        _task("a", "running", phase="started"),
        _task("b", "retrying", phase="attempt", attempt=2, tries=3, after="read timeout"),
        _task("c", "done", phase="finished", usage={"in": 1, "out": 2}),
        _task("d", "error", phase="failed", error="gave up"),
    ])
    # wait for the render the colour read depends on — the component debounces 80ms, and
    # reading a style off a node that is not there yet is how a UI test pins nothing
    expect(ui_page.locator(".lt-task")).to_have_count(4)
    expect(ui_page.locator('[data-lt-status="retrying"] .lt-dot')).to_be_visible()

    ink = {s: ui_page.evaluate(
        "(s) => getComputedStyle(document.querySelector("
        "`[data-lt-status='${s}'] .lt-dot`)).backgroundColor", s) for s in STATES}
    assert len(set(ink.values())) == 4, f"two dock states render in the same ink: {ink}"
    # and the retrying ink is the warn one the stylesheet defines, not a fallthrough grey
    warn = ui_page.evaluate(
        "() => { const p = document.createElement('div');"
        " p.style.backgroundColor = 'var(--warn)'; document.body.append(p);"
        " const c = getComputedStyle(p).backgroundColor; p.remove(); return c; }")
    assert ink["retrying"] == warn, f"retrying paints {ink['retrying']}, not --warn ({warn})"


def test_a_retrying_child_keeps_its_group_row_honest(ui, ui_page):
    """The group row counts what is in flight. Counting only `running` reported a group whose
    single child was retrying as `no calls` — the F572 shape, rebuilt by a second in-flight
    status that one predicate did not know about."""
    _open_dock(ui_page, ui.url)
    _fire(ui_page, [
        {"event": "llm_process", "phase": "opened", "id": "p1", "kind": "wizard",
         "label": "Routine build"},
        _task("x", "retrying", phase="attempt", attempt=2, tries=3, after="read timeout",
              process_id="p1"),
    ])
    expect(ui_page.locator(".lt-proc-count").first).to_have_text("1 running")


def test_an_event_during_a_snapshot_read_is_not_overwritten_by_it(ui, ui_page):
    """The snapshot was taken before the call ended, and arrives after its event."""
    held = hold_requests(ui_page, "**/api/llm-tasks")
    _open_dock(ui_page, ui.url)
    until(lambda: held, what="the snapshot read", page=ui_page)
    _fire(ui_page, [_task("t1", "running", phase="started"), _task("t1", "done", phase="finished"),
                    _task("t2", "running", phase="started")])
    held[0].fulfill(json={"processes": [], "tasks": [
        {"id": "t1", "status": "running", "purpose": "turn t1"},
        {"id": "t0", "status": "done", "purpose": "turn t0"}]})
    try:
        expect(ui_page.locator(".lt-task", has_text="turn t0")).to_have_count(1)    # it has landed
        expect(ui_page.locator(".lt-task", has_text="turn t1")).to_have_attribute(
            "data-lt-status", "done")
        expect(ui_page.locator(".lt-task", has_text="turn t2")).to_have_count(1)
        expect(ui_page.locator(".lt-head-n")).to_have_text("1 running")
    finally:
        release(ui_page, "**/api/llm-tasks", held[1:])      # the periodic re-reads since


def test_a_group_unfolds_from_the_keyboard_and_keeps_the_focus(ui, ui_page):
    _open_dock(ui_page, ui.url)
    _fire(ui_page, [
        {"event": "llm_process", "phase": "opened", "id": "p1", "kind": "run", "label": "A run"},
        _task("x", "running", phase="started", process_id="p1")])
    head = ui_page.locator(".lt-proc-head")
    expect(head).to_have_attribute("aria-expanded", "false")
    ui_page.locator(".lt-close").focus()
    ui_page.keyboard.press("Tab")
    expect(head).to_be_focused()
    ui_page.keyboard.press("Enter")
    expect(head).to_have_attribute("aria-expanded", "true")
    expect(ui_page.locator(".lt-proc-children .lt-task")).to_have_count(1)
    expect(head).to_be_focused()
    _fire(ui_page, [_task("y", "running", phase="started", process_id="p1")])   # a repaint
    expect(ui_page.locator(".lt-proc-children .lt-task")).to_have_count(2)
    expect(head).to_be_focused()
    ui_page.keyboard.press(" ")
    expect(ui_page.locator(".lt-proc-children")).to_have_count(0)
