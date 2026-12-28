"""Where a routine's commands run and whether it has a screen in the machine are two choices, on the
routine page as in a conversation; both wait for the accept, or for the conversation's next reply."""

from __future__ import annotations

import yaml
from playwright.sync_api import expect

from ui_helpers import start_conversation, unfold, visible_toast


def _open(ui, page):
    page.goto(f"{ui.url}/#/routine/uir")
    unfold(page)
    return page.locator('[data-group="Where it runs"]')


def _config(ui) -> dict:
    return yaml.safe_load((ui.routine_dir("uir") / "routine.yaml").read_text(encoding="utf-8"))


def test_the_commands_move_to_the_machine_with_the_accept(ui, ui_page):
    group = _open(ui, ui_page)
    expect(group).to_contain_text("There is one machine for all")
    expect(group.get_by_role("radio", name="Landlock jail")).to_be_checked()
    group.get_by_role("radio", name="Virtual machine").check()
    expect(group.locator(".sf-was")).to_contain_text("Landlock jail")
    assert _config(ui).get("isolation", "landlock") == "landlock"
    ui_page.locator("[data-accept]").click()
    expect(ui_page.locator(".accept-bar")).to_be_hidden()
    assert _config(ui)["isolation"] == "vm"
    assert "desktop-sessions" not in _config(ui).get("permissions", []), "a screen is its own choice"


def test_the_screen_comes_with_its_util_and_leaves_with_it(ui, ui_page):
    """The switch is the permission and what it requires. The ability cards edit the same draft, so
    they must show it, and nothing else the routine holds may move."""
    path = ui.routine_dir("uir") / "routine.yaml"
    path.write_text(yaml.safe_dump({**_config(ui), "permissions": ["scheduling"]}), encoding="utf-8")
    group = _open(ui, ui_page)
    screen = group.locator("[data-machine-screen]")
    expect(screen).not_to_be_checked()
    screen.check()
    card = ui_page.locator('[data-ability="desktop-sessions"] input[type="checkbox"]')
    expect(card).to_be_checked()
    ui_page.locator("[data-accept]").click()
    expect(ui_page.locator(".accept-bar")).to_be_hidden()
    held = _config(ui)
    assert set(held["permissions"]) == {"scheduling", "desktop-sessions"}
    assert "desktop" in held["capabilities"]["utils"]
    assert held.get("isolation", "landlock") == "landlock"

    screen.uncheck()
    expect(card).not_to_be_checked()
    ui_page.locator("[data-accept]").click()
    expect(ui_page.locator(".accept-bar")).to_be_hidden()
    after = _config(ui)
    assert after["permissions"] == ["scheduling"]
    assert "desktop" not in after["capabilities"].get("utils", [])


def test_a_conversation_moves_from_its_header(ui, ui_page):
    slug, _ = start_conversation(ui, ui_page, "Where do your commands run?")
    ui_page.locator(".conv-caps > summary").click()
    ui_page.locator("[data-isolation]").get_by_role("radio", name="Virtual machine").check()
    expect(visible_toast(ui_page)).to_contain_text("commands run in the Virtual machine")
    raw = yaml.safe_load((ui.conversations / slug / "routine.yaml").read_text(encoding="utf-8"))
    assert raw["isolation"] == "vm"


def test_settings_leads_to_the_machine(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/settings?section=machine")
    ui_page.get_by_role("link", name="what it may reach").click()
    expect(ui_page.locator("#view h1")).to_have_text("What the machine may reach")
