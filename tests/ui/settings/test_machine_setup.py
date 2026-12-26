"""The dialog that sets a machine up, one step at a time and with the network stubbed: it leaves a
machine that can be reached, replaces none that is there, and a late answer changes no step it is
not for."""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import expect

from rsched.secrets import store as secrets
from settings_page import call, open_settings_section, refuse, saved_file, toast
from ui_helpers import held_requests, round_trip, until

HOST_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPinnedKey"
KEY_MADE = {"generated": True, "key_var": "BOX_SSH_KEY"}
ADMIN = "admin account, e.g. alex"


@pytest.fixture
def network(ui, monkeypatch):
    """A machine that answers its scan, and its login once `reachable` holds something. Also the
    logins that were made with a password."""
    monkeypatch.setattr(secrets, "secrets_path", lambda: ui.tmp / "secrets.env")
    reachable: list[bool] = []
    logins: list[tuple] = []

    def remote(_server, args, _env):
        if args[0] == "scan-host":
            return 0, json.dumps({"host_key": HOST_KEY}), ""
        return (0, json.dumps({"ok": True}), "") if reachable else (1, "", "Authentication failed")

    monkeypatch.setattr("rsched.web.settings.machines._run_remote", remote)
    monkeypatch.setattr("rsched.machines.access.run_with_password",
                        lambda *a, **kw: logins.append((a[3], a[4], kw)) or {"ok": True})
    return reachable, logins


@pytest.fixture
def account_step(ui, ui_page):
    """The dialog past its first step, the machine's address, with that machine called "box"."""
    def reach():
        ui_page.route("**/api/settings/machines/scan",
                      lambda r: r.fulfill(json={"ok": True, "host_key": HOST_KEY}))
        open_settings_section(ui, ui_page, "machines")
        ui_page.locator("[data-mach-wizard-open]").click()
        dialog = ui_page.locator("[data-mach-wizard]")
        expect(dialog).to_contain_text("Step 1 of 4")
        dialog.get_by_placeholder("host name or IP, e.g. 192.168.0.50").fill("box.lan")
        expect(dialog.get_by_placeholder("name", exact=True)).to_have_value("box")
        dialog.locator("[data-wiz-next]").click()
        return dialog

    return reach


def _key_step(dialog, mode: str, user: str):
    expect(dialog).to_contain_text("Step 2 of 4")
    expect(dialog.locator('[data-wiz-step="host"]')).to_have_count(0)     # one step at a time
    dialog.locator(f'[data-wiz-mode="{mode}"]').check()
    dialog.get_by_placeholder("account name").fill(user)
    dialog.locator("[data-wiz-next]").click()
    expect(dialog).to_contain_text("Step 3 of 4")
    expect(dialog).to_contain_text("saved as the secret BOX_SSH_KEY")


def test_a_password_sets_a_machine_up(ui, ui_page, network, account_step):
    """Used once, to install a key made for this machine. What stays is the machine, its pinned
    identity and the name of the secret that holds the key."""
    reachable, logins = network
    reachable.append(True)
    dialog = account_step()
    _key_step(dialog, "account", "alex")
    dialog.get_by_placeholder("password").fill("pw")
    dialog.locator("[data-wiz-next]").click()
    expect(dialog).to_contain_text("Step 4 of 4")
    expect(dialog).to_contain_text("Connected as alex@box.lan")
    assert logins == [("alex", "pw", {"sudo": False})]
    stored = saved_file(ui)["machines"]["box"]
    assert (stored["user"], stored["key_var"], stored["host_key"]) == (
        "alex", "BOX_SSH_KEY", HOST_KEY)
    assert "OPENSSH PRIVATE KEY" in secrets.load_secrets()["BOX_SSH_KEY"]
    dialog.locator("[data-wiz-next]").click()
    expect(ui_page.locator('[data-mach="box"]')).to_contain_text("alex@box.lan")


def test_a_pasted_command_is_noticed_when_its_key_lands(ui_page, network, account_step):
    """Without a password to give, a person runs one line on the machine itself, and the dialog
    finds out by trying."""
    reachable, _logins = network
    ui_page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    dialog = account_step()
    _key_step(dialog, "agent", "agent")
    expect(dialog).to_contain_text("admin who can sudo")
    dialog.locator("[data-wiz-paste]").click()
    expect(dialog.locator("[data-wiz-command]")).to_have_value(
        re.compile(r"^sudo env AGENT_USER=agent "))
    dialog.locator("[data-wiz-next]").click()                    # copies it
    reachable.append(True)                                       # ... and it was run
    expect(dialog).to_contain_text("Connected as agent@box.lan")


def test_a_machine_that_has_the_name_is_not_replaced(ui, ui_page, account_step):
    """The dialog stays at the name and says why."""
    call(ui, ui_page, "PUT", "machines/box",
         {"name": "box", "host": "10.0.0.9", "user": "gpu", "exclusive": True})
    dialog = account_step()
    expect(dialog.locator("[data-wiz-out]")).to_contain_text("already a machine called box")
    expect(dialog).to_contain_text("Step 1 of 4")
    stored = saved_file(ui)["machines"]["box"]
    assert (stored["host"], stored["exclusive"]) == ("10.0.0.9", True)


def test_a_key_that_lands_after_back_leaves_the_account_step_alone(ui_page, account_step):
    """The reader has gone back to change the account, and must not be moved on under their
    hands."""
    with held_requests(ui_page, "**/api/settings/machines/box/key", method="POST") as held:
        dialog = account_step()
        dialog.locator("[data-wiz-next]").click()
        until(lambda: held, what="the key request", page=ui_page)
        dialog.get_by_role("button", name="back").click()
        expect(dialog).to_contain_text("Step 2 of 4")
        held.pop().fulfill(json=KEY_MADE)
        round_trip(ui_page)
        expect(dialog.get_by_placeholder("account name")).to_be_visible()
        expect(dialog.get_by_placeholder("password")).to_have_count(0)


def test_a_refused_login_drops_the_password_and_keeps_the_rest(ui_page, account_step):
    """The dialog no longer says that it is logging in, and the account's name is still there to be
    mended. The machine was stored a step before, so the closed dialog leaves it in the table."""
    ui_page.route("**/api/settings/machines/box/key", lambda r: r.fulfill(json=KEY_MADE))
    seen = refuse(ui_page, "**/api/settings/machines/box/install", "POST")
    dialog = account_step()
    dialog.locator("[data-wiz-next]").click()
    dialog.get_by_placeholder(ADMIN).fill("root-ish")
    dialog.get_by_placeholder("password").fill("pw-s3cret")
    dialog.locator("[data-wiz-next]").click()
    expect(toast(ui_page)).to_contain_text("refused by the test")
    assert [body["password"] for body in seen] == ["pw-s3cret"]
    expect(dialog.locator("[data-wiz-out]")).to_have_text("")
    expect(dialog.get_by_placeholder("password")).to_have_value("")
    expect(dialog.get_by_placeholder(ADMIN)).to_have_value("root-ish")
    dialog.get_by_title("close").click()
    expect(ui_page.locator('[data-mach="box"]')).to_contain_text("agent@box.lan")


def test_a_machine_stored_as_the_dialog_closed_is_listed(ui_page, account_step):
    """The save was already on its way, so the table behind has to show what it brought."""
    with held_requests(ui_page, "**/api/settings/machines/box", method="PUT") as held:
        dialog = account_step()
        dialog.locator("[data-wiz-next]").click()
        until(lambda: held, what="the machine save", page=ui_page)
        dialog.get_by_title("close").click()
        expect(dialog).to_have_count(0)
    expect(ui_page.locator('[data-mach="box"]')).to_contain_text("agent@box.lan")
