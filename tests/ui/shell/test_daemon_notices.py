"""What the daemon is about to do or not doing is said on the page: scheduling that is paused, and
by whom, and a restart that waits for a quiet moment."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json
from rsched.scheduling import pause


def test_the_pause_control_swaps_with_a_notice_that_resumes(ui, ui_page):
    """The notice says what the pause does to active runs and that it is not the routines' own, and
    holds the one way back while it stands."""
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.get_by_role("button", name="pause scheduling").click()
    notice = ui_page.locator(".panel.warn")
    expect(notice).to_contain_text("Scheduling is paused")
    expect(notice).to_contain_text("active routines pause after their current turn")
    expect(notice).to_contain_text("not individual pauses")
    expect(ui_page.get_by_role("button", name="pause scheduling")).to_be_hidden()
    ui_page.get_by_role("button", name="resume scheduling").click()
    expect(ui_page.locator("body")).not_to_contain_text("Scheduling is paused")
    expect(ui_page.get_by_role("button", name="pause scheduling")).to_be_visible()


def test_the_notice_names_a_drain_and_the_operator_can_take_it_over(ui, ui_page):
    """A pause a drain holds is lifted by that drain: the notice says whose it is, and the pause
    button stays, because clicking it is how the operator keeps scheduling paused."""
    pause.hold(ServerConfig(routines_home=ui.routines), "gateway")
    ui_page.goto(f"{ui.url}/#/routines")
    notice = ui_page.locator(".panel.warn")
    expect(notice).to_contain_text("held by gateway")
    ui_page.get_by_role("button", name="pause scheduling").click()
    expect(notice).to_contain_text("not individual pauses")
    expect(notice).not_to_contain_text("held by")
    expect(ui_page.get_by_role("button", name="pause scheduling")).to_be_hidden()


def test_the_lamp_says_that_a_restart_is_waiting(ui, ui_page):
    """A requested restart blocks no work, so it is announced and not sprung on the reader. The
    lamp's own words also name the build and the server's time zone."""
    atomic_write_json(ui.routines / ".control" / "restart.request", {})
    ui_page.goto(f"{ui.url}/#/routines")
    lamp = ui_page.locator("#daemon-dot")
    expect(lamp).to_have_class(re.compile("restart-pending"))
    expect(lamp).to_have_attribute("title", re.compile("a restart is pending"))
    expect(lamp).to_have_attribute("title", re.compile(r"rsched \d+\.\d+\.\d+.*\n.*time zone"))
