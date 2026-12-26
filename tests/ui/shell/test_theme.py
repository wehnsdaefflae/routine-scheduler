"""The colour theme: the one a reader chose paints the page, in the tokens of that theme alone."""

from __future__ import annotations

import pytest


def _load_with_theme(ui, ui_page, theme: str):
    # the same pre-load seed the token uses (conftest), so the inline <head> script in index.html
    # applies the theme BEFORE first paint exactly as it does for a real visit
    ui_page.add_init_script(f"localStorage.setItem('rsched_theme', {theme!r})")
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector(".topbar")


def _luminance(rgb: str) -> float:
    """Rough perceived luminance (0-255) of an `rgb(...)`/`rgba(...)` string."""
    nums = [float(x) for x in rgb.replace("rgba(", "").replace("rgb(", "").rstrip(")").split(",")[:3]]
    r, g, b = nums
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize(("theme", "light"), [("light", True), ("dark", False)])
def test_the_chosen_theme_paints_the_surfaces(ui, ui_page, theme, light):
    """The page declares the theme and its rail resolves to that theme's arm of the token."""
    _load_with_theme(ui, ui_page, theme)
    state = ui_page.evaluate("""() => ({
      theme: document.documentElement.dataset.theme,
      scheme: getComputedStyle(document.documentElement).colorScheme,
      rail: getComputedStyle(document.querySelector('.topbar')).backgroundColor })""")
    assert (state["theme"], state["scheme"]) == (theme, theme), state
    lum = _luminance(state["rail"])
    assert lum > 160 if light else lum < 96, f"{theme} painted {state} (luminance {lum:.0f})"


#: What a chip or a banner says, and the token each state is drawn in.
STATE_INKS = """() => {
  const probe = (cls, style) => {
    const e = document.createElement('span');
    if (cls) e.className = cls; if (style) e.style.color = style;
    document.body.append(e);
    const c = getComputedStyle(e).color; e.remove(); return c;
  };
  const token = (name) => probe('', `var(${name})`);
  return { failed: [probe('chip failed'), token('--err')],
           finished: [probe('chip finished'), token('--ok')],
           running: [probe('chip running'), token('--live')],
           waiting_user: [probe('chip waiting_user'), token('--summons')] };
}"""


def test_a_states_ink_is_its_token_and_differs_between_the_themes(ui, ui_page):
    """Colour is STATE and comes from the tokens, which hold a value for each theme: an ink written
    out as a literal would stay the other theme's, and two states of one ink say nothing."""
    seen = {}
    for theme in ("light", "dark"):
        ui_page.goto(f"{ui.url}/#/help")
        ui_page.wait_for_selector("#view h1")
        ui_page.evaluate("(t) => { document.documentElement.dataset.theme = t; }", theme)
        seen[theme] = ui_page.evaluate(STATE_INKS)
        for state, (ink, token) in seen[theme].items():
            assert ink == token, f"{state} is not drawn in its token on {theme}: {ink} / {token}"
        assert len({ink for ink, _ in seen[theme].values()}) == len(seen[theme]), seen[theme]
    for state, (ink, _token) in seen["light"].items():
        assert ink != seen["dark"][state][0], f"{state} has one ink for both themes: {ink}"


def test_the_document_declares_both_schemes(ui, ui_page):
    """A browser that darkens pages by itself reads its opt-out from the document's own meta element
    and not from the stylesheet, so without it a light choice is painted dark over the top."""
    _load_with_theme(ui, ui_page, "light")
    content = ui_page.evaluate(
        "() => document.querySelector('meta[name=\"color-scheme\"]')?.content || ''")
    assert "light" in content and "dark" in content, f"color-scheme meta missing/partial: {content!r}"


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_search_icon_is_drawn_in_the_themes_own_ink(ui, ui_page, theme):
    """An icon in a data URI cannot read a token, so its stroke would be one theme's literal: the
    magnifier is a mask filled with the token instead."""
    _load_with_theme(ui, ui_page, theme)
    ui_page.wait_for_selector(".gsearch .gs-input")
    state = ui_page.evaluate("""() => {
      const p = document.createElement("span");
      p.style.color = "var(--ink-3)"; document.body.append(p);
      const ink3 = getComputedStyle(p).color; p.remove();
      return { ink3,
               icon: getComputedStyle(document.querySelector(".gsearch"), "::before").backgroundColor,
               image: getComputedStyle(document.querySelector(".gsearch .gs-input")).backgroundImage };
    }""")
    assert state["icon"] == state["ink3"], f"the search icon is not --ink-3 on {theme}: {state}"
    assert state["image"] == "none", f"a literal-coloured icon still rides the input: {state}"
