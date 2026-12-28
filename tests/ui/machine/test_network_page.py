"""The machine's network page: the rule is a draft until it is saved, the server judges it while it is
typed, and what it would open or close is said before anybody confirms it."""

from __future__ import annotations

import re

import pytest
import yaml
from playwright.sync_api import expect

from machine_builders import console_world
from rsched.config import load_server_config
from ui_helpers import confirm_modal, round_trip, visible_toast
from viewports import PHONE


@pytest.fixture
def world(monkeypatch):
    with console_world(monkeypatch) as found:
        yield found


def _stored(ui) -> dict | None:
    return yaml.safe_load((ui.tmp / "config.yaml").read_text()).get("machine_network")


def _open(ui, page):
    page.goto(f"{ui.url}/#/machine/network")
    expect(page.locator("[data-net-preview]")).not_to_contain_text("checking")
    return page.locator("#view")


def _entry(view, at: int = 0):
    return view.get_by_label("address, range or host name").nth(at)


def _mode(view, name: str):
    return view.get_by_role("radio", name=re.compile(name))


def test_a_new_instance_is_told_that_its_rule_reaches_nothing(ui, ui_page):
    view = _open(ui, ui_page)
    expect(view).to_contain_text("can reach nothing at all: no website, no model")
    expect(_mode(view, "Allow only")).to_be_checked()
    expect(view.get_by_role("button", name="save the rule")).to_be_disabled()
    expect(ui_page.locator("#crumbs")).to_have_text(re.compile("Machine.*network"))


def test_an_entry_is_judged_as_it_is_typed_and_saved_only_on_the_click(ui, ui_page):
    view = _open(ui, ui_page)
    save = view.get_by_role("button", name="save the rule")
    view.get_by_role("button", name="+ add an entry").click()
    expect(_entry(view)).to_be_focused()
    ui_page.keyboard.type("192.0.2.300")
    expect(view.locator(".net-verdict")).to_contain_text("'192.0.2.300' is not")
    expect(_entry(view)).to_have_attribute("aria-invalid", "true")
    expect(save).to_be_disabled()
    expect(_entry(view)).to_be_focused()

    _entry(view).fill("Example.org")
    expect(view.locator(".net-kind")).to_have_text("host name")
    expect(view.locator("[data-net-reach]")).to_contain_text("can reach example.org, and cannot")
    view.get_by_label("note").fill("the shop")
    expect(view).to_contain_text("Not saved yet")
    round_trip(ui_page)
    assert _stored(ui) is None, "a draft reached the config"

    save.click()
    expect(visible_toast(ui_page)).to_contain_text("network rule saved")
    assert _stored(ui) == {"mode": "allow", "entries": ["example.org"]}
    expect(save).to_be_disabled()
    ui_page.reload()
    expect(_entry(view)).to_have_value("example.org")
    expect(view.get_by_label("note")).to_have_value("the shop")


def test_a_switch_of_mode_asks_once_and_names_what_it_opens(ui, ui_page):
    """A no leaves the mode as it was, and a yes is still only the draft's."""
    view = _open(ui, ui_page)
    view.get_by_role("button", name="+ add an entry").click()
    _entry(view).fill("198.51.100.0/24")
    _mode(view, "Block what").click()
    dialog = ui_page.get_by_role("dialog")
    expect(dialog).to_contain_text("Becomes reachable: everything that is not listed")
    expect(dialog).to_contain_text("Becomes unreachable: 198.51.100.0/24")
    dialog.get_by_role("button", name="cancel").click()
    expect(_mode(view, "Allow only")).to_be_checked()

    _mode(view, "Block what").click()
    confirm_modal(ui_page, "switch")
    expect(view.locator("[data-net-reach]")).to_contain_text(
        "can reach the internet and the home network, this console included, and cannot reach "
        "198.51.100.0/24")
    assert _stored(ui) is None
    view.get_by_role("button", name="discard").click()
    expect(_mode(view, "Allow only")).to_be_checked()
    expect(_entry(view)).to_have_count(0)
    expect(view).not_to_contain_text("Not saved yet")


def test_the_model_gateway_is_one_click(ui, ui_page):
    ui.server_cfg.endpoints["dummy"].base_url = "http://192.0.2.10:4000/v1"
    view = _open(ui, ui_page)
    gateway = view.locator("[data-verdict]")
    expect(gateway).to_have_attribute("data-verdict", "unreachable")
    view.get_by_role("button", name="+ model gateway: dummy").click()
    expect(_entry(view)).to_have_value("192.0.2.10")
    expect(view.get_by_label("note")).to_have_value("model gateway: dummy")
    expect(gateway).to_have_attribute("data-verdict", "reachable")
    view.get_by_role("button", name="+ model gateway: dummy").click()
    expect(_entry(view)).to_have_count(1)


def test_a_rule_that_cannot_be_read_is_repaired_on_the_page(ui, ui_page):
    """Its readable parts are kept, the wrong one is marked, and the save puts a rule in place."""
    path = ui.tmp / "config.yaml"
    raw = yaml.safe_load(path.read_text())
    path.write_text(yaml.safe_dump({**raw, "machine_network": {
        "mode": "block", "entries": ["example.org", "192.0.2.300"]}}))
    ui.server_cfg.machine_network = load_server_config(path)[0].machine_network
    view = _open(ui, ui_page)
    expect(view.locator("[data-net-problem]")).to_contain_text("nothing runs in the machine")
    expect(_mode(view, "Block what")).to_be_checked()
    expect(view.locator(".net-bad .net-verdict")).to_contain_text("192.0.2.300")
    view.locator(".net-bad").get_by_role("button", name="remove").click()
    view.get_by_role("button", name="save the rule").click()
    expect(view.locator("[data-net-problem]")).to_have_count(0)
    assert _stored(ui) == {"mode": "block", "entries": ["example.org"]}


def test_the_page_says_what_the_machine_really_applies(ui, ui_page, world):
    """The saved rule and the one in force are two facts; and a broker that is silent is unknown."""
    world.broker.network.refresh()
    view = _open(ui, ui_page)
    force = view.locator(".net-force")
    expect(force).to_contain_text("The machine applies “allow only what is listed” with 0 entries")
    world.settings(network={"mode": "block", "entries": ["old.example.org"]})
    world.broker.network.refresh()
    ui_page.reload()
    expect(force).to_contain_text("still applies another rule")
    world.server.shutdown()
    world.server.server_close()
    world.server = None
    ui_page.reload()
    expect(force).to_contain_text("unknown")


def test_a_check_that_fails_leaves_nothing_to_save(ui, ui_page):
    view = _open(ui, ui_page)
    ui_page.route("**/api/settings/machine/network/check",
                  lambda r: r.fulfill(status=500, json={"detail": "no answer"}))
    view.get_by_role("button", name="+ add an entry").click()
    _entry(view).fill("example.org")
    expect(view.locator("[data-net-preview]")).to_contain_text("could not be checked: no answer")
    expect(view.get_by_role("button", name="save the rule")).to_be_disabled()


def test_what_is_typed_while_a_save_is_out_stays_a_draft(ui, ui_page):
    view = _open(ui, ui_page)
    view.get_by_role("button", name="+ add an entry").click()
    _entry(view).fill("example.org")
    save = view.get_by_role("button", name="save the rule")
    expect(save).to_be_enabled()

    held = []
    ui_page.route("**/api/settings/machine/network", held.append)
    save.click()
    round_trip(ui_page)
    _entry(view).fill("example.net")
    held[0].continue_()
    expect(visible_toast(ui_page)).to_contain_text("network rule saved")
    expect(_entry(view)).to_have_value("example.net")
    expect(view).to_contain_text("Not saved yet")
    expect(save).to_be_enabled()
    assert _stored(ui) == {"mode": "allow", "entries": ["example.org"]}


def test_what_was_blocked_is_listed_and_goes_into_the_draft_by_a_click(world, ui, ui_page):
    """Listing it changes nothing, and neither does the click before the rule is saved."""
    for address, user in (("192.168.249.2", "routines/alpha"), ("192.168.249.3", "routines/beta")):
        world.sessions.blocked.holds(address, user)
        world.helper.unread.append({"from": address, "to": "pypi.org", "port": "",
                                    "at": world.clock.now})
    world.helper.unread.append({"from": "192.168.249.2", "to": "203.0.113.9", "port": "tcp 443",
                                "at": world.clock.now - 60})
    view = _open(ui, ui_page)
    listed = view.locator("[data-net-blocked] li")
    expect(listed).to_have_count(2)
    expect(listed.first).to_contain_text(re.compile("pypi.org.*(alpha, beta|beta, alpha)"))
    expect(listed.nth(1)).to_contain_text("203.0.113.9 (tcp 443)")
    listed.first.get_by_role("button").click()
    expect(_entry(view)).to_have_value("pypi.org")
    expect(listed.first.get_by_role("button")).to_have_count(0)
    expect(view).to_contain_text("Not saved yet")
    round_trip(ui_page)
    assert _stored(ui) is None


def test_the_page_fits_a_phone(ui, ui_page):
    ui_page.set_viewport_size(PHONE)
    view = _open(ui, ui_page)
    view.get_by_role("button", name="+ add an entry").click()
    _entry(view).fill("a-rather-long-name.of-a-service.example.org")
    expect(view.locator("[data-net-reach]")).to_contain_text("a-rather-long-name")
    assert ui_page.evaluate("() => document.documentElement.scrollWidth") <= PHONE["width"] + 1
