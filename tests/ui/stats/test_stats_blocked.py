"""The fleet's BLOCKED WORK, on a page someone opens (R2653)."""

import json

from playwright.sync_api import expect


def _blocked(ui, rows) -> None:
    """Put health events on the instance's stream, the way the engine writes them."""
    control = ui.routines / ".control"
    control.mkdir(parents=True, exist_ok=True)
    with (control / "health-events.jsonl").open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")


def _now_iso(page) -> str:
    """A stamp inside the fold's 7-day window, in the shape `ids.now_iso` writes (local time
    with its offset) — the fold compares instants, so the offset must be there."""
    return page.evaluate("() => new Date().toISOString().replace('Z', '+00:00')")


def _a_counted_run(ui) -> None:
    """Stats renders its body only once the instance HAS a run (`if (!t.runs)` short-circuits
    to an empty state), so every case here needs one — the blocked panel is a section of that
    page, not a page of its own."""
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok")


def test_the_panel_renders_what_the_fleet_owed_and_did_not_do(ui, ui_page):
    _a_counted_run(ui)
    ts = _now_iso(ui_page)
    _blocked(ui, [
        {"ts": ts, "event": "fire_refused", "routine": "uir", "run_id": "",
         "detail": "the routine was still active"},
        {"ts": ts, "event": "fire_refused", "routine": "uir", "run_id": "",
         "detail": "the routine was still active (again)"},
        {"ts": ts, "event": "backup_stale", "routine": "", "run_id": "",
         "detail": "no completed snapshot for 4 days"},
    ])
    ui_page.goto(f"{ui.url}/#/stats")
    section = ui_page.locator(".stat-section", has=ui_page.get_by_role("heading",
                                                                      name="Blocked work"))
    expect(section).to_be_visible()
    # the event, the SERVER's label for it, the count, and the newest detail
    expect(section).to_contain_text("fire_refused")
    expect(section).to_contain_text("a fire produced no run")
    expect(section).to_contain_text("the routine was still active (again)")
    expect(section).to_contain_text("backup_stale")
    # a routine subject links to its page; an instance-wide event says so instead of a blank
    expect(section.get_by_role("link", name="uir")).to_be_visible()
    expect(section).to_contain_text("the instance")


def test_a_healthy_fleet_still_gets_the_panel_saying_so(ui, ui_page):
    """An absent panel and a healthy one are indistinguishable — so the healthy one exists."""
    _a_counted_run(ui)
    ui_page.goto(f"{ui.url}/#/stats")
    section = ui_page.locator(".stat-section", has=ui_page.get_by_role("heading",
                                                                      name="Blocked work"))
    expect(section).to_be_visible()
    expect(section).to_contain_text("nothing blocked")


def test_a_corrected_run_leaves_the_panel_and_its_lane_close_says_so(ui, ui_page):
    """F637/F703. A run that ended not-ok, was resumed and finished `ok` must read `ok` here
    too: its own row goes (the work was done), while the lane close it stopped STAYS — those
    members really did not run — and stops claiming the member failed.
    """
    _a_counted_run(ui)
    ts = _now_iso(ui_page)
    _blocked(ui, [
        {"ts": ts, "event": "wrong_turn_detected", "routine": "uir", "run_id": "uir:r1",
         "reason": "attempts_exhausted", "turn": 4, "detail": "turn 4: out of attempts"},
        {"ts": ts, "event": "lane_chain_stopped", "routine": "grp-77", "run_id": "lr-4",
         "detail": "morning: 2 member runs, 1 not-ok (uir)", "stopped_by": "uir:r1"},
        {"ts": ts, "event": "run_corrected", "routine": "uir", "run_id": "uir:r1",
         "superseded": ["wrong_turn_detected"], "detail": "resumed and finished ok"},
    ])
    ui_page.goto(f"{ui.url}/#/stats")
    section = ui_page.locator(".stat-section", has=ui_page.get_by_role("heading",
                                                                      name="Blocked work"))
    expect(section).to_be_visible()
    expect(section).not_to_contain_text("wrong_turn_detected")
    expect(section).to_contain_text("lane_chain_stopped")
    expect(section).to_contain_text("superseded")
    expect(section).to_contain_text("corrected")


def test_the_event_says_whether_its_subject_is_a_lane(ui, ui_page):
    """A minted lane id has a slug's shape, so its characters cannot tell the two apart: the row of
    a lane event leads to where lanes live. A daemon pass can fail on anything, so its subject is
    linked only when it is a routine the instance knows."""
    _a_counted_run(ui)
    ts = _now_iso(ui_page)
    _blocked(ui, [
        {"ts": ts, "event": "lane_fire_refused", "routine": "lane-3235d2ee", "run_id": "",
         "detail": "the previous chain is still in flight"},
        {"ts": ts, "event": "scheduler_tick_error", "routine": "lane-77aa00bb", "run_id": "",
         "detail": "KeyError"},
        {"ts": ts, "event": "scheduler_tick_error", "routine": "(daemon)", "run_id": "",
         "detail": "OSError"},
        {"ts": ts, "event": "scheduler_tick_error", "routine": "uir", "run_id": "",
         "detail": "ValueError"},
    ])
    ui_page.goto(f"{ui.url}/#/stats")
    section = ui_page.locator(".stat-section", has=ui_page.get_by_role("heading",
                                                                      name="Blocked work"))
    refused = section.locator("tbody tr", has_text="lane_fire_refused")
    expect(refused.get_by_role("link", name="a lane")).to_have_attribute("href", "#/routines")
    expect(refused).to_contain_text("lane-3235d2ee")
    for unknown in ("lane-77aa00bb", "(daemon)"):
        row = section.locator("tbody tr", has_text=unknown)
        expect(row).to_have_count(1)
        expect(row.locator("a")).to_have_count(0)
    known = section.locator("tbody tr", has_text="ValueError")
    expect(known.get_by_role("link", name="uir")).to_have_attribute("href", "#/routine/uir")


def test_a_lane_subject_is_not_parsed_into_a_route(ui, ui_page):
    """A lane id is opaque by the fold's own contract: the row links to where lanes live, and
    never to a route built out of the id's characters."""
    _a_counted_run(ui)
    _blocked(ui, [{"ts": _now_iso(ui_page), "event": "lane_chain_stopped",
                   "routine": "grp-3235d2ee", "run_id": "", "detail": "member 2 failed"}])
    ui_page.goto(f"{ui.url}/#/stats")
    section = ui_page.locator(".stat-section", has=ui_page.get_by_role("heading",
                                                                      name="Blocked work"))
    link = section.get_by_role("link", name="a lane")
    expect(link).to_have_attribute("href", "#/routines")
    expect(section).to_contain_text("grp-3235d2ee")


def test_the_row_says_what_its_subject_is_and_the_page_keeps_no_list_of_events(ui, ui_page):
    """An event this page has never heard of still leads to the right place, by the subject kind
    the server sends; a repo is linked only when it is a routine's."""
    _a_counted_run(ui)
    ts = _now_iso(ui_page)
    row = {"means": "something due did not happen", "kind": "incident", "count": 1,
           "first_ts": ts, "last_ts": ts, "detail": "d"}
    ui_page.route("**/api/health/blocked?*", lambda r: r.fulfill(json={
        "window_days": 7, "incident_total": 4, "standing_rows": 0, "rows": [
            {**row, "event": "new_lane_event", "subject": "lane-1", "subject_kind": "lane"},
            {**row, "event": "new_routine_event", "subject": "unkept", "subject_kind": "routine"},
            {**row, "event": "new_repo_event", "subject": "library", "subject_kind": "repo"},
            {**row, "event": "new_repo_event", "subject": "uir", "subject_kind": "repo"}]}))
    ui_page.goto(f"{ui.url}/#/stats")
    rows = ui_page.locator(".stat-section", has=ui_page.get_by_role(
        "heading", name="Blocked work")).locator("tbody tr")
    expect(rows.nth(0).locator("a")).to_have_attribute("href", "#/routines")
    expect(rows.nth(1).locator("a")).to_have_attribute("href", "#/routine/unkept")
    expect(rows.nth(2).locator("a")).to_have_count(0)
    expect(rows.nth(3).locator("a")).to_have_attribute("href", "#/routine/uir")
