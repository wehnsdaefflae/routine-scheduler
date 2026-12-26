"""The console's DOM helpers, evaluated as pure functions in the browser's ESM context."""

from __future__ import annotations

import re

from playwright.sync_api import expect

_EL_PROBE = """() => import('/static/lib/util.js').then((m) => {
    const refused = (attrs) => {
        try { m.el('button', attrs); return null; } catch (e) { return e.name; }
    };
    let clicks = 0;
    const wired = m.el('button', { onclick: () => { clicks += 1; } }, 'x');
    wired.click();
    const camel = m.el('button', { onClick: () => { clicks += 10; } }, 'y');
    camel.click();
    const absent = m.el('button', { onclick: null, class: null, title: false }, 'z');
    return {
        lower: refused({ onclick: 'window.pwned = 1' }),
        upper: refused({ ONCLICK: 'window.pwned = 1' }),
        mixed: refused({ onMouseOver: 'window.pwned = 1' }),
        truthy: refused({ onload: true }),
        clicks,
        absentAttrs: absent.getAttributeNames(),
        pwned: window.pwned === 1,
    };
})"""


def test_el_refuses_an_inline_handler_string(ui, ui_page):
    """Such a string would be run as code, whatever put it together. A function is wired, under any
    case of its name, and null or false leaves an attribute out."""
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    out = ui_page.evaluate(_EL_PROBE)
    assert (out["lower"], out["upper"], out["mixed"], out["truthy"]) == ("TypeError",) * 4
    assert out["pwned"] is False
    assert out["clicks"] == 11
    assert out["absentAttrs"] == []


def test_a_landing_opens_every_fold_above_and_flashes_once(ui, ui_page):
    """A target inside closed folds would be landed on unseen, and folds beside it stay as they are.
    The flash is dropped at its end, so that a second landing flashes again."""
    ui_page.clock.install()
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    out = ui_page.evaluate("""() => Promise.all([import('/static/lib/util.js'),
                                                  import('/static/lib/landing.js')])
      .then(async ([m, landing]) => {
        const inner = m.el('details', {}, m.el('summary', {}, 'in'), m.el('p', {}, 'target'));
        const outer = m.el('details', {}, m.el('summary', {}, 'out'), inner);
        const aside = m.el('details', {}, m.el('summary', {}, 'aside'));
        document.body.append(m.el('div', {}, outer, aside));
        const target = inner.querySelector('p');
        landing.openFolds(target);
        landing.flash(target);
        const lit = target.classList.contains('ref-flash');
        target.id = 'landed';
        return { outer: outer.open, inner: inner.open, aside: aside.open, lit };
    })""")
    assert out == {"outer": True, "inner": True, "aside": False, "lit": True}
    ui_page.clock.run_for(3_000)
    expect(ui_page.locator("#landed")).not_to_have_class(re.compile("ref-flash"))
