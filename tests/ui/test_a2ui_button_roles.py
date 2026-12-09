"""The answer-host catalog's BUTTON VOCABULARY in the browser, where the class a role paints can actually be read: a button says what it MEANS (`role`) and how much room its band gives it (`density`), and this catalog turns the pair into the console's own class — so every combination the four class-shaped names used to spell is drawn by composition, with no name added for a combination, and the one class string a surface could previously choose for itself is no longer reachable from a surface at all; a role the vocabulary does not carry, and a control whose role no surface stated, are both REFUSED in place with a machine-readable code while the surface around them stands, because a silent fallback to a plain button is how the vocabulary it replaces grew its fourth member.
"""

from __future__ import annotations

import pytest

#: Every layer a driven body needs, plus the ANSWER-HOST catalog — importing `widgets-answer.js`
#: is what registers it, so a body that omits it draws a CATALOG_ERROR for every component here.
HARNESS = """
    const surface = await import('/static/a2ui/surface.js');
    const render = await import('/static/a2ui/render.js');
    await import('/static/a2ui/widgets-layout.js');
    const answer = await import('/static/a2ui/widgets-answer.js');
    window.__store = new surface.SurfaceStore();
    window.__host = document.createElement('div');
    document.body.append(window.__host);
    window.__id = answer.ANSWER_HOST_CATALOG_ID;
    window.__mount = (id) => render.mountSurface(window.__host, window.__store, id,
        {onEvent: () => {}});
"""


@pytest.fixture
def role_page(ui, ui_page):
    """A signed-in console page ready to import the modules, which are served from `static/` and
    therefore load exactly as a user's browser loads them. This module keeps its own setup rather
    than importing a sibling test module's builder, because D256 is dissolving those imports."""
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    return ui_page


def drive(page, body: str):
    """Run `body` in the page with every layer imported, and bring its result back as JSON."""
    return page.evaluate(f"async () => {{{HARNESS}\n{body}}}")


def _buttons(page, buttons: str):
    """Mount one surface of ActionButtons and read back the class each one painted."""
    return drive(page, f"""
        const buttons = {buttons};
        window.__store.apply({{createSurface: {{
            surfaceId: "roles", catalogId: window.__id,
            components: [
                {{id: "root", component: "ConsoleStack", variant: "plain",
                  children: buttons.map((_, i) => "b" + i)}},
                ...buttons.map((b, i) => ({{id: "b" + i, component: "ActionButton",
                                            label: "act", ...b}})),
            ]}}}});
        window.__mount("roles");
        return {{
            classes: [...window.__host.querySelectorAll('button')].map(n => n.className),
            errors: [...window.__host.querySelectorAll('.a2-error')].map(n => n.dataset.code),
        }};
    """)


def test_a_role_and_a_density_compose_into_the_consoles_own_class(role_page):
    """The vocabulary's whole point, as DOM: four roles at two densities draw the eight class
    strings this console's stylesheet reads, built by composition from two independent facts —
    so the three class strings the four old names spelled are still painted, and a ninth
    combination would need no ninth name."""
    out = _buttons(role_page, """[
        {role: "commit"}, {role: "choice"}, {role: "alternate"}, {role: "dismiss"},
        {role: "commit", density: "compact"}, {role: "choice", density: "compact"},
        {role: "alternate", density: "compact"}, {role: "dismiss", density: "compact"},
    ]""")
    assert out["errors"] == []
    assert out["classes"] == [
        "btn primary a2-node", "btn a2-node", "btn a2-node", "btn a2-node",
        "btn small primary a2-node", "btn small a2-node", "btn small a2-node",
        "btn small a2-node",
    ]


@pytest.mark.renders_errors
def test_a_density_defaults_and_a_role_never_does(role_page):
    """The asymmetry the vocabulary rests on: a density is a property of the BAND, so a control
    that says nothing takes the regular one and draws exactly as it would with `regular` spelled
    out — while a role is the one thing only the surface knows, so a button whose meaning nobody
    stated is refused rather than drawn, which is precisely the shape every call site had before
    the conversion."""
    out = _buttons(role_page, """[
        {role: "alternate"}, {role: "alternate", density: "regular"}, {},
    ]""")
    assert out["classes"] == ["btn a2-node", "btn a2-node"]
    assert out["errors"] == ["UNKNOWN_BUTTON_ROLE"]


@pytest.mark.renders_errors
def test_a_role_the_vocabulary_does_not_carry_is_refused_in_place(role_page):
    """A name outside the vocabulary draws the renderer's error in that component's place, with
    its code and the roles it could have been — and the surface around it stands, because
    progressive rendering means one undrawable control must not take a band down. A silent
    fallback to a plain button is what let a look-shaped vocabulary accrete a name per surface."""
    out = drive(role_page, """
        window.__store.apply({createSurface: {
            surfaceId: "bad", catalogId: window.__id,
            components: [
                {id: "root", component: "ConsoleStack", variant: "plain",
                 children: ["good", "bad"]},
                {id: "good", component: "ActionButton", role: "commit", label: "answer"},
                {id: "bad", component: "ActionButton", role: "smallPrimary", label: "apply"},
            ]}});
        window.__mount("bad");
        const err = window.__host.querySelector('.a2-error');
        return {
            code: err.dataset.code, message: err.textContent,
            sibling: window.__host.querySelector('button').className,
        };
    """)
    assert out["code"] == "UNKNOWN_BUTTON_ROLE"
    assert "commit, choice, alternate, dismiss" in out["message"]
    assert out["sibling"] == "btn primary a2-node", "one bad role took the whole surface down"


@pytest.mark.renders_errors
def test_a_density_the_vocabulary_does_not_carry_is_refused_the_same_way(role_page):
    """The density half of the same guard, which is the half a test of roles alone would leave
    free: `small` was a class-shaped variant name, and naming it as a density must be refused
    rather than quietly dropped, or the old vocabulary survives in a second field."""
    out = _buttons(role_page, """[{role: "choice", density: "small"}]""")
    assert out["classes"] == []
    assert out["errors"] == ["UNKNOWN_BUTTON_ROLE"]
