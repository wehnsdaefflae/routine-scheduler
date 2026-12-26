"""The machine catalog, and binding a machine where it is used: a save keeps everything the entry
holds, and a login that may be root is marked."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from conversation_page import open_settings
from rsched.config import MachineConfig
from rsched.core.paths import read_yaml
from rsched.machines import privilege
from settings_page import call, open_settings_section, saved_file, toast
from ui_helpers import start_conversation, stored_config, unfold, until


@pytest.fixture
def gpu_box(ui):
    """A GPU box that takes one job at a time, in the live catalog and in the file a save
    rewrites."""
    def add(page):
        call(ui, page, "PUT", "machines/gpu-box", {
            "name": "gpu-box", "host": "10.0.0.9", "user": "rsched", "exclusive": True})
        return page.locator('[data-mach="gpu-box"]')

    return add


def test_a_machine_is_added_from_the_page(ui, ui_page):
    """The form says which of its two keys is whose, for one is a secret and the other the server's
    identity. Everything typed is stored and shown, and the form is empty for the next one."""
    open_settings_section(ui, ui_page, "machines")
    expect(ui_page.locator("[data-mach-empty]")).to_contain_text("no machines yet")
    ui_page.locator('[data-add="machine"] summary').click()
    for said in ("private SSH login key", "SERVER's identity key",
                 "host key (pinned server identity)"):
        expect(ui_page.get_by_text(said)).to_be_visible()
    for field, value in (("name (gpu-box)", "gpu-box"), ("host / IP", "10.0.0.9"),
                         ("ssh user", "rsched"), ("KEY_VAR (Secrets)", "GPUBOX_SSH_KEY"),
                         ("share to mount, e.g. /srv/shared (optional)", "/srv/shared")):
        ui_page.get_by_placeholder(field).fill(value)
    ui_page.locator("[data-mach-exclusive]").check()
    ui_page.get_by_role("button", name="save machine").click()
    expect(toast(ui_page)).to_contain_text("gpu-box saved")

    row = ui_page.locator('[data-mach="gpu-box"]')
    expect(row).to_contain_text("rsched@10.0.0.9")
    expect(row).to_contain_text("mnt/gpu-box/")
    stored = saved_file(ui)["machines"]["gpu-box"]
    assert {name: stored[name] for name in ("host", "key_var", "share", "exclusive")} == {
        "host": "10.0.0.9", "key_var": "GPUBOX_SSH_KEY", "share": "/srv/shared",
        "exclusive": True}
    expect(ui_page.locator("[data-mach-exclusive]")).not_to_be_checked()


def test_editing_a_machine_keeps_it_exclusive(ui, ui_page, gpu_box):
    """A save replaces the whole entry, so a field that the form left out would be lost with it, and
    two jobs would then share one card."""
    row = gpu_box(ui_page)
    open_settings_section(ui, ui_page, "machines")
    expect(row).to_contain_text("exclusive")
    row.get_by_role("button", name="edit").click()
    expect(ui_page.locator("[data-mach-exclusive]")).to_be_checked()
    ui_page.get_by_placeholder("one-line description").fill("RTX 4090")
    ui_page.get_by_role("button", name="save machine").click()
    expect(toast(ui_page)).to_contain_text("gpu-box saved")
    stored = saved_file(ui)["machines"]["gpu-box"]
    assert (stored["description"], stored["exclusive"]) == ("RTX 4090", True)


def test_a_typed_name_reaches_the_server_whole(ui, ui_page):
    """It is part of an address, where a "#" would cut it short, and the box would be stored under
    another name than the one typed. Whole, it is refused."""
    open_settings_section(ui, ui_page, "machines")
    ui_page.locator('[data-add="machine"] summary').click()
    ui_page.get_by_placeholder("name (gpu-box)").fill("gpu#box")
    ui_page.get_by_placeholder("host / IP").fill("10.0.0.9")
    ui_page.get_by_placeholder("ssh user").fill("rsched")
    ui_page.get_by_role("button", name="save machine").click()
    expect(ui_page.locator("#toast.err:not([hidden])")).to_contain_text("machine name must be")
    assert not saved_file(ui).get("machines")


@pytest.mark.parametrize("home", ["routine", "conversation"])
def test_a_machine_is_bound_where_it_is_used(ui, ui_page, home):
    """One card in both places. A routine's change waits for its one accept, so its card has no save
    of its own; a conversation's is saved at once."""
    machine = MachineConfig(host="10.0.0.9", user="rsched", description="RTX 4090", tags=["gpu"])
    machine.name = "gpu-box"
    ui.server_cfg.machines = {"gpu-box": machine}
    box = ui_page.locator("label", has_text="gpu-box").locator("input[type=checkbox]")
    if home == "routine":
        config = ui.routine_dir("uir") / "routine.yaml"
        ui_page.goto(f"{ui.url}/#/routine/uir")
        unfold(ui_page)
        panel = ui_page.locator("#sec-machines + .panel")
        panel.locator("label", has_text="gpu-box").locator("input[type=checkbox]").check()
        expect(panel.locator("button", has_text="save")).to_have_count(0)
        ui_page.locator(".accept-bar [data-accept]").click()
        expect(toast(ui_page)).to_contain_text("accepted")
    else:
        _slug, home = start_conversation(ui, ui_page, "stabilize the videos on the gpu box")
        config = home / "routine.yaml"
        open_settings(ui_page, "label:has-text('gpu-box')")
        box.check()
        ui_page.get_by_role("button", name="save machines").click()
        expect(toast(ui_page)).to_contain_text("machines saved")
    until(lambda: read_yaml(config).get("machines") == ["gpu-box"], what="the bound machine")


def test_a_root_login_is_marked_and_the_routine_picks_what_is_checked(ui, ui_page, gpu_box):
    """A login nobody has looked at counts as root, in the catalog and on the routine that uses it.
    Which of the routine's commands are then checked is a change like any other: remote ones, until
    a person says more."""
    row = gpu_box(ui_page)
    open_settings_section(ui, ui_page, "machines")
    expect(row.locator('[data-mach-privilege="unknown"]')).to_contain_text("treated as root")

    ui_page.goto(f"{ui.url}/#/routine/uir")
    unfold(ui_page)
    expect(ui_page.locator("#sec-machines + .panel [data-mach-root]")).to_have_count(1)
    checked = ui_page.locator("[data-root-check]")
    expect(checked).to_have_value("remote")
    checked.select_option("any")
    ui_page.locator(".accept-bar [data-accept]").click()
    expect(toast(ui_page)).to_contain_text("accepted")
    until(lambda: stored_config(ui).get("root_check") == "any", what="the accepted check")

    privilege.record(ui.server_cfg.routines_home, "gpu-box", ui.server_cfg.machines["gpu-box"],
                     privileged=False, why="uid 1000")
    open_settings_section(ui, ui_page, "machines")
    expect(row.locator('[data-mach-privilege="user"]')).to_contain_text("unprivileged login")
