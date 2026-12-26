"""The console is set in sans-serif and monospaced faces alone, as the browser resolves them."""

from __future__ import annotations

SERIF_NAMES = ("serif", "georgia", "charter", "palatino", "baskerville", "garamond", "cambria",
               "constantia", "iowan old style", "times new roman", "times", "mincho", "songti",
               "batang")

RESOLVED = """() => {
  const root = getComputedStyle(document.documentElement);
  const probe = document.createElement('div');
  probe.className = 'prose'; probe.textContent = 'x';
  document.body.append(probe);
  const prose = getComputedStyle(probe).fontFamily;
  probe.remove();
  return { display: root.getPropertyValue('--f-display').trim(),
           mono: root.getPropertyValue('--f-mono').trim(),
           prose: root.getPropertyValue('--f-prose').trim(),
           "a prose block": prose,
           "the page": getComputedStyle(document.body).fontFamily };
}"""


def test_no_type_role_resolves_to_a_serif_face(ui, ui_page):
    """A role whose token is missing falls back to the browser's own face, which is a serif one, so
    every role is read where it is used and must be there."""
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector(".topbar")
    for role, stack in ui_page.evaluate(RESOLVED).items():
        assert stack, f"the console serves no face for {role}"
        # the generic `sans-serif` contains the word and is its opposite
        named = stack.lower().replace("sans-serif", "")
        found = [n for n in SERIF_NAMES if n in named]
        assert not found, f"the console's {role} type is serif ({found}): {stack}"
