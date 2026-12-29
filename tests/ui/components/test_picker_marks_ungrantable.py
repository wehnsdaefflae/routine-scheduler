"""A folder the grant will always refuse is marked in the picker, before the click, not after it:
the picker used to offer a home directory and the grant then refused it for containing a
credential store — six identical refusals in 32 seconds on 2026-12-26 — so it stays browsable,
because descending past the store is the way out, and it simply cannot be selected."""

from __future__ import annotations

import re
from pathlib import Path

from playwright.sync_api import expect

from rsched.permissions import fsroots
from ui_helpers import open_conversation_setup, picker_ready
from ui_shots import shoot

LISTING = re.compile(r"/api/fs/list")



def _home_with_a_store(ui, monkeypatch) -> Path:
    """A home directory holding a credential store, with the grant's store list pointed at it."""
    home = ui.tmp / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / "notes").mkdir()
    monkeypatch.setattr(fsroots, "never_grantable_stores", lambda: (str(home / ".ssh"),))
    fsroots._GUARDED.clear()
    return home


def test_a_folder_containing_a_store_cannot_be_selected_and_says_why(ui, ui_page, monkeypatch):
    """The operator has to learn it here. The grant refuses it whatever the picker does, so an
    enabled button only moves the refusal one click later — and the refusal named no action."""
    home = _home_with_a_store(ui, monkeypatch)
    open_conversation_setup(ui, ui_page)
    ui_page.get_by_role("button", name="+ add directory…").first.click()
    dlg = ui_page.get_by_role("dialog", name=re.compile("folder"))
    picker_ready(dlg)
    dlg.locator("input.code").fill(str(home))
    ui_page.keyboard.press("Enter")

    select = dlg.get_by_role("button", name="select this folder")
    expect(select).to_be_disabled()
    expect(dlg).to_contain_text("cannot be granted")
    expect(dlg).to_contain_text(str(home / ".ssh"))
    expect(dlg).to_contain_text("Open a subfolder that holds no credentials")
    shoot(ui_page, "picker-ungrantable")


def test_the_way_out_is_open_the_subfolder_is_selectable(ui, ui_page, monkeypatch):
    """Marking it would be a dead end if the folder could not be browsed past: a subfolder
    holding no store is the grant the operator wanted, and it must be reachable and selectable."""
    home = _home_with_a_store(ui, monkeypatch)
    open_conversation_setup(ui, ui_page)
    ui_page.get_by_role("button", name="+ add directory…").first.click()
    dlg = ui_page.get_by_role("dialog", name=re.compile("folder"))
    picker_ready(dlg)
    dlg.locator("input.code").fill(str(home))
    ui_page.keyboard.press("Enter")
    expect(dlg.get_by_role("button", name="select this folder")).to_be_disabled()

    dlg.get_by_role("button", name=re.compile("notes")).click()
    expect(dlg.locator("input.code")).to_have_value(re.compile(r"/home/notes$"))
    expect(dlg.get_by_role("button", name="select this folder")).to_be_enabled()
    expect(dlg).not_to_contain_text("cannot be granted")
    shoot(ui_page, "picker-selectable")
