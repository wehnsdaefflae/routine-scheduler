"""What a row of the effective surface offers the reader: the act it names, where pressing it lands,
and nothing at all where there is nothing to do."""

from __future__ import annotations

from playwright.sync_api import expect

from helpers import write_util
from rsched.fleet import lanes
from rsched.secrets import store as secrets
from surface_rows import (
    ABILITY,
    ACCEPT,
    CONTROL,
    FIX,
    MACHINES,
    PANEL,
    SCHEDULE,
    SECRETS_SECTION,
    STRIP,
    SWITCH,
    hold,
    hold_needs_shell,
    hold_remote_machines,
    lands_on,
    open_routine,
    operable,
    settings_post,
    surface_row,
    wording,
)

CLICKABLE = "[data-fix], .fix-link, a, button"
SECRET_EXPOSURE = "#sec-secret-exposure"
ANY_FLASH = """() => [...document.querySelectorAll('[class]')].filter(
  (n) => [...n.classList].some((c) => c.toLowerCase().includes('flash'))).length"""


def _strip_row(ui_page, entity: str):
    """The same node as the STRIP renders it — above the hero, where a failure is read first."""
    strip = ui_page.locator(STRIP)
    strip.wait_for(state="attached")
    if strip.evaluate("(n) => n.tagName === 'DETAILS' && !n.open"):
        strip.locator("summary").click()
    row = ui_page.locator(f'{STRIP} .setup-row[data-entity="{entity}"]')
    row.wait_for(state="visible")
    return row


def test_a_failing_row_offers_the_switch_it_named(ui, ui_page):
    """A held doc whose required action is off: the row names the missing switch, and so does its
    offer, or the reader hunts for it through a panel of toggles."""
    hold_needs_shell(ui)
    row = surface_row(ui_page, ui, "permission:needs-shell")
    expect(row.locator(".setup-sev")).to_have_text("fails")
    expect(row).to_contain_text("shell")              # the diagnosis names the missing switch
    offer = row.locator(FIX)
    expect(offer).to_have_count(1)
    expect(offer).to_have_attribute("data-fix", "switch_on")
    # …and so does the offer: "switch it on" over an unnamed capability sends the reader
    # hunting through a panel of toggles for the one the row was talking about.
    assert "switch on shell" in wording(offer), (
        f"the fix does not name the missing capability: {wording(offer)!r}")


def test_the_offer_lands_on_the_control_not_the_top_of_the_panel(ui, ui_page):
    """The press lands on the failing card and not on the panel that holds every card, and the
    switch there stages exactly the capability the row named."""
    hold_needs_shell(ui)
    row = surface_row(ui_page, ui, "permission:needs-shell")
    ui_page.wait_for_selector(ABILITY)

    flash = lands_on(ui_page, row.locator(CONTROL), ABILITY)
    assert flash["on"], (
        "the flash lit a region around the failing ability rather than the ability itself: "
        f"{flash['classes']}")
    # the control really is what you arrived at: the switch in that card, asked for by the row
    # it sits in rather than as "a button somewhere inside the card"
    switch = ui_page.locator(SWITCH)
    operable(switch, "switch on what the held doc requires")
    assert ui_page.evaluate("() => location.hash").startswith("#/routine/uir")
    switch.click()
    with ui_page.expect_request(settings_post) as sent:
        ui_page.locator(ACCEPT).click()
    assert "shell" in sent.value.post_data_json["changes"]["capabilities"]["actions"]


def test_a_satisfied_row_offers_nothing_to_click(ui, ui_page):
    """A met row is a statement and not a task: one clickable row among settled ones reopens the
    question it closed."""
    store = ui.tmp / "ok-store"
    store.mkdir()
    write_util(ui.server_cfg, "okstore", fs=f"rw {store}")
    hold(ui, capabilities={"utils": ["okstore"]}, fs_write_roots=[str(store)])

    row = surface_row(ui_page, ui, f"fs-write:{store}")
    assert "sev-ok" in (row.get_attribute("class") or "")
    expect(row.locator(".setup-sev")).to_have_text("ok")
    expect(row.locator(CLICKABLE)).to_have_count(0)


def test_a_fix_that_lives_elsewhere_says_so_and_goes_there(ui, ui_page):
    """A secret is added to the instance's store, which no panel here holds: the row says it leaves
    the page and lands on the section that owns the store."""
    write_util(ui.server_cfg, "poster", secrets="UI_FIX_TOKEN")
    hold(ui, capabilities={"utils": ["poster"]})

    row = surface_row(ui_page, ui, "secret:UI_FIX_TOKEN")
    expect(row.locator(".setup-sev")).to_have_text("fails")
    offer = row.locator(FIX)
    expect(offer).to_have_attribute("data-fix", "add_secret")
    assert "settings" in wording(offer).lower(), (
        f"a fix that leaves the page has to say where it goes: {wording(offer)!r}")

    # A journey, not a jump: a link to a route whose landing is the section owning the store
    # rather than the top of Settings.
    control = row.locator(CONTROL)
    expect(control).to_have_attribute("href", "#/settings?section=secrets")
    control.click()
    ui_page.wait_for_function("() => location.hash.startsWith('#/settings')")
    ui_page.wait_for_selector(SECRETS_SECTION)


def test_an_offer_for_one_of_a_class_never_prints_the_asterisk(ui, ui_page):
    """A doc that expects any one machine names no instance of it, so the offer names the class in
    words and never prints the read model's `*`."""
    hold_remote_machines(ui)
    row = surface_row(ui_page, ui, "machine:*")
    expect(row.locator(".setup-sev")).to_have_text("interrupts")
    offer = row.locator(FIX)
    expect(offer).to_have_attribute("data-fix", "bind_machine")

    words = wording(offer)
    assert "*" not in words, f"the wildcard reached the screen: {words!r}"
    assert "machine" in words.lower(), (
        f"the offer names neither a machine nor the class it wants one from: {words!r}")
    # and it still goes somewhere: an unnamed need is not an unactionable one
    lands_on(ui_page, row.locator(CONTROL), MACHINES)


def test_a_withheld_secret_is_a_statement_with_nothing_to_press(ui, ui_page):
    """A declined secret is a settled decision: its row says what that costs and offers nothing,
    while the dial to change it stays in its panel (F609)."""
    secrets.set_secret("UI_FIX_TOKEN", "v")
    write_util(ui.server_cfg, "poster", secrets="UI_FIX_TOKEN")
    hold(ui, capabilities={"utils": ["poster"]},
               grants={"secret:UI_FIX_TOKEN": False})

    row = surface_row(ui_page, ui, "secret:UI_FIX_TOKEN")
    expect(row.locator(".setup-sev")).to_have_text("note")
    expect(row.locator(FIX)).to_have_count(0)
    expect(row.locator(CONTROL)).to_have_count(0)
    # the row still SAYS what the decision costs — demoting it is not silencing it
    assert "declined" in row.inner_text().lower()

    # …and the dial that takes the decision back is where it always was, at "withhold"
    dial = ui_page.locator('[data-secret-row="UI_FIX_TOKEN"] select')
    expect(dial).to_have_value("false")
    expect(ui_page.locator(SECRET_EXPOSURE)).to_have_count(1)


def test_a_lane_suppressed_cron_offers_this_routines_own_schedule(ui, ui_page):
    """Of the two ways to settle a cron the lane suppresses, the first offered is this routine's
    own: rescheduling the lane would move every other member to repair one stale line here."""
    lane = lanes.create(ui.routines, name="Nightly", members=[{"slug": "uir"}], cron="0 3 * * *")
    hold(ui, capabilities={"actions": ["write_recipe"]})

    row = surface_row(ui_page, ui, "schedule:cron")
    expect(row.locator(".setup-sev")).to_have_text("note")
    expect(row).to_contain_text("0 7 * * 1")          # what the file says
    expect(row).to_contain_text("0 3 * * *")          # what actually fires
    offer = row.locator(FIX)
    expect(offer).to_have_attribute("data-fix", "lane_schedule")

    # the PRIMARY act stays on this page and is this routine's own schedule; whether the lane is
    # offered after it is a judgement call the row is free to make
    primary = row.locator(CONTROL).first
    assert "fix-away" not in (primary.get_attribute("class") or ""), (
        "the first thing offered leaves for instance state shared with every other member")
    expect(primary).to_have_attribute("data-fix-section", "sec-schedule")
    lands_on(ui_page, primary, SCHEDULE)

    # the row in the same table that is NOT unmet and therefore says nothing
    settled = ui_page.locator(f'{PANEL} [data-surface-row="action:write_recipe"]')
    expect(settled.locator(".setup-sev")).to_have_text("note")
    expect(settled.locator(FIX)).to_have_count(0)
    expect(settled.locator(CONTROL)).to_have_count(0)

    # …and the SECOND offer, which leaves for the page that owns the lane, arrives at the
    # control that reschedules it — the same claim the primary makes, on the other surface.
    alt = row.locator(CONTROL).nth(1)
    if alt.count():
        assert (alt.get_attribute("href") or "").startswith("#/routines")
        alt.click()
        ui_page.wait_for_function("() => location.hash.startsWith('#/routines')")
        operable(ui_page.locator(f'tr[data-lane-row="{lane["id"]}"] [data-lane-edit]'),
                  "reschedule the lane")


def test_the_strip_offers_the_same_act_as_the_panel(ui, ui_page):
    """The strip above the page is read first, so it carries the same offer in the same words as
    the full panel, and pressing it lands in the same place."""
    hold_needs_shell(ui)
    open_routine(ui_page, ui)

    strip = _strip_row(ui_page, "permission:needs-shell")
    panel = ui_page.locator(f'{PANEL} [data-surface-row="permission:needs-shell"]')
    panel.wait_for(state="visible")

    up = strip.locator(FIX)
    expect(up).to_have_count(1)
    expect(up).to_have_attribute("data-fix", "switch_on")
    # Compared on the CONTROL's own words rather than on the rendered line, so the claim is about
    # what the two say and not about how compactly either lays it out.
    here, there = wording(strip.locator(CONTROL)), wording(panel.locator(CONTROL))
    assert here == there, f"the two readings of one row disagree: {here!r} vs {there!r}"

    # and it is an affordance, not a caption: pressing it from the strip lands where the panel's
    # copy lands
    flash = lands_on(ui_page, strip.locator(CONTROL), ABILITY)
    assert flash["on"], (
        f"the strip's offer flashed something other than the failing ability: {flash['classes']}")


def test_the_strip_stays_silent_about_a_row_that_is_not_unmet(ui, ui_page):
    """A note about a deliberate switch reaches the strip too: it rests folded and offers nothing,
    or a flag that is always up is read by nobody."""
    hold(ui, capabilities={"actions": ["write_recipe"]})
    open_routine(ui_page, ui)

    strip = ui_page.locator(STRIP)
    expect(strip).to_be_visible()
    expect(strip.locator("summary")).to_contain_text("1 note")
    assert strip.evaluate("(n) => n.tagName === 'DETAILS' && !n.open"), \
        "a note-only strip must rest folded — a flag that is always up is a flag nobody reads"
    expect(strip.locator('.setup-row[data-entity="action:write_recipe"]')).to_be_hidden()

    # and opening it, the way a reader does, reaches the statement itself
    row = _strip_row(ui_page, "action:write_recipe")
    expect(row.locator(".setup-sev")).to_have_text("note")
    expect(row.locator(FIX)).to_have_count(0)
    expect(row.locator(CONTROL)).to_have_count(0)
    assert "rewrite its own instructions" in row.inner_text()


def test_a_fix_with_nowhere_to_land_disables_itself(ui, ui_page):
    """A control whose destination is gone greys out and says where it is not; one that scrolls to
    nothing leaves the reader unsure who missed what."""
    hold_needs_shell(ui)
    row = surface_row(ui_page, ui, "permission:needs-shell")
    ui_page.wait_for_selector(ABILITY)

    control = row.locator(CONTROL)
    control.scroll_into_view_if_needed()
    # Take the destination (heading AND panel) away and press in ONE task, read off that node: a
    # re-render between separate calls can restore the section or swap in a fresh button.
    seen = control.evaluate("""(button) => {
      const h = document.getElementById('sec-permissions');
      h?.nextElementSibling?.remove();
      h?.remove();
      const start = window.scrollY;
      button.click();
      return {start, now: window.scrollY, disabled: button.disabled, title: button.title};
    }""")
    assert seen["disabled"], "a control whose destination is gone stayed pressable"
    later = ui_page.evaluate("() => window.scrollY")
    assert seen["now"] == seen["start"] == later, "the page moved to nothing"
    assert ui_page.evaluate(ANY_FLASH) == 0, "something flashed for a destination that is gone"
    assert "not on this page" in seen["title"].lower(), (
        f"a disabled offer has to say why: {seen['title']!r}")
