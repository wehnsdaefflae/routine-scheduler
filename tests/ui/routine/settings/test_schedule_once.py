"""Routine-page Schedule-once card: an armed one-shot renders (fire time, reason, id),
Cancel removes its spool request, and arming from the UI (datetime-local -> absolute UTC)
writes a new request. DOM and the on-disk request spool are both asserted."""

import re
from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect

from rsched.scheduling import schedule_once
from ui_helpers import open_section


def _seed(ui, slug="uir", *, reason="seeded check"):
    fire = datetime.now(UTC) + timedelta(days=5)
    return schedule_once.arm(ui.routines, slug, fire_at=fire, reason=reason,
                             requested_by="ui")


def _open(ui, ui_page):
    """The routine page with Schedule once — in Schedule & gate's "more" — unfolded. Arming a
    one-shot is an ACTION rather than a setting, so it takes effect on its own button."""
    open_section(ui, ui_page, "sec-schedule-once")


def test_schedule_once_card_renders_and_cancels(ui, ui_page):
    _seed(ui)
    _open(ui, ui_page)
    row = ui_page.locator(".oneshot-row")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("one-shot")
    expect(row).to_contain_text("seeded check")
    expect(row).to_contain_text("armed by ui")
    assert len(schedule_once.pending_requests(ui.routines, "uir")) == 1

    row.get_by_role("button", name="cancel").click()
    ui_page.locator(".modal-overlay").get_by_role("button", name="cancel one-shot").click()
    # the row vanishing + the spool request going are the durable assertions (a toast expires)
    expect(ui_page.locator(".oneshot-row")).to_have_count(0)
    expect(ui_page.locator(".oneshot-body")).to_contain_text("no one-shot armed")
    assert schedule_once.pending_requests(ui.routines, "uir") == []


def test_schedule_once_arm_from_ui(ui, ui_page):
    _open(ui, ui_page)
    expect(ui_page.locator(".oneshot-body")).to_contain_text("no one-shot armed")
    when_local = (datetime.now(UTC).astimezone() + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M")
    ui_page.locator("input.oneshot-at").fill(when_local)
    ui_page.locator("input.oneshot-reason").fill("from the ui")
    ui_page.get_by_role("button", name="arm one-shot").click()
    expect(ui_page.locator(".oneshot-row")).to_have_count(1)
    reqs = schedule_once.pending_requests(ui.routines, "uir")
    assert len(reqs) == 1
    rec = schedule_once.read_request(reqs[0])
    assert rec["reason"] == "from the ui" and rec["requested_by"] == "ui"
    assert rec["fire_at"] > datetime.now(UTC).isoformat()


def test_a_double_pressed_arm_arms_one_one_shot(ui, ui_page):
    """The spool keeps every request it is handed, so two presses armed two one-shots for the
    same instant. The button rests while its POST is out (util.js act)."""
    _open(ui, ui_page)
    when_local = (datetime.now(UTC).astimezone() + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M")
    ui_page.locator("input.oneshot-at").fill(when_local)

    def slow(route):                    # hold the POST so the second press lands while it is out
        if route.request.method == "POST":
            ui_page.wait_for_timeout(400)
        route.continue_()

    ui_page.route("**/api/routines/uir/schedule-once", slow)
    ui_page.get_by_role("button", name="arm one-shot").dblclick()
    expect(ui_page.locator(".oneshot-row")).to_have_count(1)
    ui_page.wait_for_timeout(500)
    assert len(schedule_once.pending_requests(ui.routines, "uir")) == 1


def test_the_card_says_when_a_one_shot_last_fired(ui, ui_page):
    """The fire ledger's instant reads as a time beside the count."""
    fired = datetime.now(UTC) - timedelta(hours=2)
    schedule_once.write_state(ui.routines, "uir", {"fires": 2, "last_fired": fired.isoformat()})
    _open(ui, ui_page)
    body = ui_page.locator(".oneshot-body")
    expect(body).to_contain_text("fired 2× as a one-shot · last ")
    expect(body.locator(".when")).to_have_attribute("title", re.compile(rf"{fired:%Y-%m-%d}T"))
    expect(body).not_to_contain_text("[object")
