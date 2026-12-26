"""The effective surface of the routine page as its browser tests read it: a row, the fix it offers,
and proof that pressing the fix brings the reader to a control that performs it."""

from __future__ import annotations

import yaml
from playwright.sync_api import expect

from ui_helpers import configure, unfold

#: The offer of an unmet row as a whole; `data-fix` holds the server's kind.
FIX = "[data-fix]"
#: The thing pressed inside it: a jump within the page, or a link to the page that owns the value.
CONTROL = ".fix-link"
#: The two readers of one join: the strip above the hero, and the full panel further down.
STRIP = "[data-setup-check]"
PANEL = "[data-surface-view]"

#: Where a fix aims: a config section by its id, an ability card by its doc slug.
SCHEDULE = "#sec-schedule"
MACHINES = "#sec-machines"
ABILITY = '.ability[data-ability="needs-shell"]'

#: The one control that performs each act, never "a control in the right region".
SWITCH = f"{ABILITY} [data-switch-on]"      # abilities/card.js: the card's own switch
ACCEPT = ".accept-bar [data-accept]"           # the settings page's ONE save
SECRETS_SECTION = "#sec-secrets"         # Settings' own secrets section — where a journey lands
# Read by name FRAGMENT: a flash is a class put on for a moment. `on`: a flashed node is the target or
# sits inside it; `around`: a flashed node contains it.
_FLASH = """(sel) => {
  const target = document.querySelector(sel);
  if (!target) return null;
  const flashed = [...document.querySelectorAll('[class]')].filter(
    (n) => [...n.classList].some((c) => c.toLowerCase().includes('flash')));
  if (!flashed.length) return null;
  return { classes: flashed.map((n) => [...n.classList].join(' ')),
           on: flashed.some((n) => target.contains(n)),
           around: flashed.some((n) => n.contains(target)) };
}"""
# A block taller than the window has arrived when its top edge is on screen.
_IN_VIEW = """(sel) => {
  const n = document.querySelector(sel);
  if (!n) return false;
  const r = n.getBoundingClientRect();
  const h = window.innerHeight;
  return r.height > 0 && r.top >= 0 && r.top < h && (r.bottom <= h || r.height > h);
}"""
# `to_be_enabled` holds for a styled div too, so the tag is asked for as well.
_CONTROL_KIND = """(n) => {
  const tag = n.tagName.toLowerCase();
  if (tag === 'a') return n.getAttribute('href') ? 'a' : 'a (no href)';
  return tag;
}"""
_OPERABLE = ("button", "input", "select", "textarea", "a")


def _permission(ui, slug: str, *, requires: dict | None = None,
                expects: dict | None = None) -> None:
    """A library CONDUCT DOC of the shape a case needs, written into the fixture library rather
    than borrowed from the seed: the seed's catalogue changes with the product; what these
    tests pin is how the surface and the page treat a doc of this SHAPE — one whose required
    action is not switched on, one that expects a machine it names no instance of.
    """
    meta = {"effect": {"with": "does the thing this fixture stands for",
                       "without": "does not", "when": "a test needs a doc of this shape"},
            "tags": ["test"], "requires": requires or {},
            **({"expects": expects} if expects else {})}
    (ui.server_cfg.permissions_home / f"{slug}.md").write_text(
        f"---\n{yaml.safe_dump(meta, allow_unicode=True)}---\n"
        f"# permission: {slug} — a fixture doc\n\nFixture conduct.\n", encoding="utf-8")


def hold_needs_shell(ui) -> None:
    """Held: a doc requiring the `shell` action, with the action switched off — a file edited by
    hand, since every save raises the mapping to cover what a held doc requires."""
    _permission(ui, "needs-shell", requires={"actions": ["shell"]})
    hold(ui, permissions=["needs-shell"])


def hold_remote_machines(ui) -> None:
    """Held: a doc that expects "a machine" — any one — and none bound."""
    _permission(ui, "remote-machines", expects={"machine": ["*"]})
    hold(ui, permissions=["remote-machines"])


def hold(ui, *, permissions=(), capabilities=None, **over) -> None:
    """Rewrite the fixture routine's config. Both layers are written EXPLICITLY every time:
    leaving either implicit means the model's defaults apply (write_util plus the doc that
    covers it), which adds rows these tests are not about — one gap, one row.
    """
    configure(ui, permissions=list(permissions),
              capabilities={"actions": [], "utils": [], **(capabilities or {})}, **over)


def open_routine(ui_page, ui):
    """The routine page at a laptop viewport. The size is realism, NOT a precondition: nothing
    here asserts what happens to be above or below the fold at this height."""
    ui_page.set_viewport_size({"width": 1100, "height": 620})
    ui_page.goto(f"{ui.url}/#/routine/uir")
    unfold(ui_page)


def surface_row(ui_page, ui, entity: str):
    """Open the routine page and return the effective-surface row for one entity."""
    open_routine(ui_page, ui)
    row = ui_page.locator(f'{PANEL} [data-surface-row="{entity}"]')
    row.wait_for(state="visible")
    return row


def wording(offer) -> str:
    """What the control puts in front of the reader — its text and whatever a hover adds."""
    return offer.evaluate(
        "(n) => [n.textContent, n.title, n.getAttribute('aria-label')].filter(Boolean).join(' ')")


def lands_on(ui_page, control, selector: str) -> dict:
    """Press `control` and prove the reader ends up looking at `selector`."""
    control.scroll_into_view_if_needed()
    settled = ui_page.evaluate(_IN_VIEW, selector)
    start = ui_page.evaluate("() => window.scrollY")
    control.click()
    flash = ui_page.wait_for_function(_FLASH, arg=selector).json_value()
    ui_page.wait_for_function(_IN_VIEW, arg=selector)
    moved = ui_page.evaluate("() => window.scrollY") != start
    assert settled or moved, (
        f"the press neither moved the page nor found {selector} already on screen")
    return flash


def operable(control, act: str) -> None:
    """`control` is ONE thing a person can press; it is not greyed out."""
    expect(control).to_have_count(1)
    kind = control.evaluate(_CONTROL_KIND)
    assert kind in _OPERABLE, f"{act}: the landing carries a <{kind}>, which nobody can operate"
    expect(control).to_be_enabled()


def settings_post(request) -> bool:
    return request.method == "POST" and request.url.endswith("/routines/uir/settings")
