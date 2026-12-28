"""Binding a rule to routines from the rule's own page: the picker the operator uses instead of
one settings card per routine."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from playwright.sync_api import expect


def _shoot(page, name: str) -> None:
    """Write the panel at desktop and phone width when a caller asks for shots.

    Nothing in the suite reads RSCHED_UI_SHOTS, so a candidate that wants a page looked at has
    to carry its own hook; the uitest container's carried_env allow-list passes the prefix.
    Unset, this costs one dict lookup and writes nothing.
    """
    out = os.environ.get("RSCHED_UI_SHOTS")
    if not out:
        return
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    was = page.viewport_size or {"width": 1280, "height": 900}
    for label, width in (("desktop", 1280), ("phone", 390)):
        page.set_viewport_size({"width": width, "height": 900})
        page.screenshot(path=str(folder / f"{name}-{label}.png"), full_page=True)
    page.set_viewport_size(was)


def _config(ui, slug: str):
    return ui.routine_dir(slug) / "routine.yaml"


def _held(ui, slug: str) -> list[str]:
    raw = yaml.safe_load(_config(ui, slug).read_text(encoding="utf-8"))
    return list(raw.get("rules") or [])


def test_the_rules_page_binds_it_to_a_routine_in_one_act(ui, ui_page):
    """Without this the only route is a config card per routine — 33 of them on the live
    instance — so the rule reaches no run at all."""
    assert "ask-policy" not in _held(ui, "uir")
    ui_page.goto(f"{ui.url}/#/library")
    ui_page.get_by_role("link", name="ask-policy", exact=True).click()
    row = ui_page.locator('[data-routine="uir"]')
    expect(row).to_be_visible()
    _shoot(ui_page, "bind-picker")
    row.locator("input[type=checkbox]").check()
    ui_page.get_by_role("button", name="bind to the picked routines").click()
    ui_page.get_by_role("button", name="bind", exact=True).click()
    expect(ui_page.locator('[data-routine="uir"] .chip')).to_have_text("holds it")
    _shoot(ui_page, "bind-bound")
    assert _held(ui, "uir") == ["ask-policy"]


def test_a_routine_that_already_holds_it_cannot_be_picked_again(ui, ui_page):
    """The second click must be visibly a no-op, not an error."""
    path = _config(ui, "uir")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    path.write_text(yaml.safe_dump({**raw, "rules": ["ask-policy"]}), encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/library")
    ui_page.get_by_role("link", name="ask-policy", exact=True).click()
    expect(ui_page.locator('[data-routine="uir"] .chip')).to_have_text("holds it")
    expect(ui_page.locator('[data-routine="uir"] input[type=checkbox]')).to_have_count(0)
