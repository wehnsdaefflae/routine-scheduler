"""The shared settings widgets (`static/components/settings/`) never show or save a value their
subject does not hold. Each is mounted on its own, or driven on the page where the defect bites."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from rsched.connections import store
from rsched.connections.store import Connection
from rsched.fleet import lanes
from ui_helpers import configure, open_conversation_setup, stored_config, unfold, until


def _evaluate(ui, page, script: str):
    page.goto(ui.url)
    page.wait_for_selector(".topbar")
    return page.evaluate(script)


def test_an_account_bound_ahead_of_connecting_survives_another_change(ui, ui_page, monkeypatch):
    """The server lets a routine bind an account that is not connected yet. The card showed that
    binding as "none" and left it out of the map every other change reports."""
    monkeypatch.setattr(store, "connections_path", lambda: ui.tmp / "connections.json")
    store.set_connection(Connection(provider="notion", account="acme", access_token="AT"))
    configure(ui, connections={"google": "later"})
    ui_page.goto(f"{ui.url}/#/routine/uir")
    unfold(ui_page)
    held = ui_page.locator('[data-conn-row="google"] select')
    expect(held).to_have_value("later")
    expect(held.locator("option:checked")).to_have_text("later (not connected)")

    ui_page.locator('[data-conn-row="notion"] select').select_option("acme")
    ui_page.locator(".accept-bar [data-accept]").click()
    until(lambda: stored_config(ui).get("connections") == {"google": "later", "notion": "acme"},
          what="both bindings")


def test_a_switched_off_lane_member_is_not_offered_a_cron_to_clear(ui, ui_page):
    """`disabled` is the off switch, not a stored time: the offer named it as the file's cron, and
    pressing it switched the routine back on."""
    configure(ui, enabled=False)
    lanes.create(ui.routines, name="Nightly", members=[{"slug": "uir"}], cron="0 3 * * *")
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    cadence = ui_page.locator("#sec-schedule + .panel div.row > select").first
    expect(cadence).to_have_value("disabled")
    expect(cadence.locator("option[value='lane-managed']")).to_have_count(1)
    expect(ui_page.locator("[data-clear-cron]")).to_have_count(0)


def test_a_rung_budget_under_the_floor_goes_back_to_the_one_held(ui, ui_page):
    out = _evaluate(ui, ui_page, """async () => {
        const { ladderIntervals } = await import('/static/components/settings/ladder.js');
        const sent = [];
        const { node } = ladderIntervals({ interval: 50, turns: 12 },
                                         { onCommit: (v) => sent.push(v) });
        const field = node.querySelector('[data-ladder-turns]');
        const enter = (v) => { field.value = v; field.dispatchEvent(new Event('change'));
                               return [field.value, node.textContent.includes('derived from')]; };
        return { refused: enter('2'), emptied: enter(''), again: enter('3'), sent };
    }""")
    assert out == {"refused": ["12", False], "emptied": ["", True], "again": ["", True],
                   "sent": [{"oversight_turns": 0}]}


def test_a_refused_root_check_write_shows_the_mode_still_held(ui, ui_page):
    out = _evaluate(ui, ui_page, """async () => {
        const { rootCheckControl } = await import('/static/components/settings/root-check.js');
        let refuse = false;
        const node = rootCheckControl('remote',
            { onSave: async () => { if (refuse) throw new Error('refused'); } });
        const select = node.querySelector('select');
        const choose = async (mode) => { select.value = mode;
            select.dispatchEvent(new Event('change'));
            await new Promise((r) => setTimeout(r)); return select.value; };
        const taken = await choose('any');
        refuse = true;
        return [taken, await choose('off')];
    }""")
    assert out == ["any", "any"]


def test_two_quick_tag_removals_both_hold(ui, ui_page):
    """The second removal was computed from the list before the first landed, and put it back."""
    out = _evaluate(ui, ui_page, """async () => {
        const { tagsEditor } = await import('/static/components/settings/tags.js');
        const sent = [];
        const node = tagsEditor(['a', 'b', 'c'], async (next) => {
            sent.push(next); await new Promise((r) => setTimeout(r, 20)); });
        const [a, b] = node.querySelectorAll('button, .x, [role=button]');
        a.click(); b.click();
        await new Promise((r) => setTimeout(r, 120));
        return { sent, left: node.textContent };
    }""")
    assert out["sent"] == [["b", "c"], ["c"]], out
    assert "c" in out["left"] and "b" not in out["left"], out


def test_no_folder_can_be_selected_before_one_is_shown(ui, ui_page):
    """With nothing listed yet the picker answered "", which became a root with no path."""
    open_conversation_setup(ui, ui_page)
    listing = re.compile(r"/api/fs/list")
    ui_page.route(listing, lambda r: r.fulfill(status=500, json={"detail": "no listing"}))
    ui_page.get_by_role("button", name="+ add directory…").first.click()
    dialog = ui_page.get_by_role("dialog", name=re.compile("folder"))
    select = dialog.get_by_role("button", name="select this folder")
    expect(dialog).to_contain_text("no listing")
    expect(select).to_be_disabled()
    ui_page.unroute(listing)
    dialog.get_by_role("button", name="go", exact=True).click()
    expect(select).to_be_enabled()
