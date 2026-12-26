"""The controls of a routine's configuration, shared by every page that has them, never show or
save a value their subject does not hold."""

from __future__ import annotations

from playwright.sync_api import expect

from rsched.connections import store
from rsched.connections.store import Connection
from rsched.fleet import lanes
from ui_helpers import configure, stored_config, unfold, until


def _evaluate(ui, page, script: str):
    page.goto(ui.url)
    page.wait_for_selector(".topbar")
    return page.evaluate(script)


def test_an_account_bound_ahead_of_connecting_survives_another_change(ui, ui_page, monkeypatch):
    """A routine may be bound to an account that is not connected yet. The card says so, and keeps it
    in the map that a change to another row sends whole."""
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
    """Off is a state and not a stored time, and clearing it would switch the routine back on."""
    configure(ui, enabled=False)
    lanes.create(ui.routines, name="Nightly", members=[{"slug": "uir"}], cron="0 3 * * *")
    ui_page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    cadence = ui_page.locator("#sec-schedule + .panel div.row > select").first
    expect(cadence).to_have_value("disabled")
    expect(cadence.locator("option[value='lane-managed']")).to_have_count(1)
    expect(ui_page.locator("[data-clear-cron]")).to_have_count(0)


def test_a_rung_budget_under_the_floor_goes_back_to_the_one_held(ui, ui_page):
    """The daemon would refuse it, so it is never sent and never left standing in the field. Emptied,
    the field means the derived budget."""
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
    """A control that keeps the refused choice tells a person that a check is off which is on."""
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
    """The second is taken from the list as the first leaves it, and not from the one still shown."""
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
