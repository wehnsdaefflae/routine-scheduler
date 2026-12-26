"""The outcome of an action shows on its row at a glance: a state has a class, and the class a look
drawn from the console's tokens, in both themes."""

from __future__ import annotations

from playwright.sync_api import expect

from transcript_page import mount, results

OK = {"kind": "util", "name": "websearch", "exit": 0, "stdout": "ok"}
FAILED = {"kind": "util", "name": "fetch", "exit": 1, "stderr": "boom"}
USAGE = {"kind": "util", "name": "json", "exit": 2, "stderr": "usage: gu json ..."}
TIMEOUT = {"kind": "util", "name": "remote", "exit": 124, "stderr": "timed out"}
HELD = {"kind": "reminder_hold", "action": "util:fs-ops mv a b",
        "reminders": [{"id": "rem-1", "scope": "local", "description": "mv overwrites"}]}

#: A result -> the state its row wears.
STATES = [
    (OK, "obs-ok"),
    (FAILED, "obs-error"),
    (USAGE, "obs-usage"),
    (TIMEOUT, "obs-timeout"),
    ({"kind": "util", "name": "gone", "missing": True, "available": []}, "obs-refused"),
    (HELD, "obs-held"),
    ({"kind": "shell", "exit": 1, "stdout": ""}, ""),
]

LOOK = """rows => rows.map((s) => { const c = getComputedStyle(s);
  return { colour: c.color, edge: c.borderLeftColor, style: c.borderLeftStyle,
           weight: Number(c.fontWeight), background: c.backgroundColor }; })"""


def _token(page, name: str) -> str:
    return page.evaluate("""(name) => {
      const p = document.createElement('span');
      p.style.color = `var(${name})`;
      document.body.append(p);
      const c = getComputedStyle(p).color;
      p.remove();
      return c; }""", name)


def _look(box) -> list[dict]:
    return box.locator(".obs-collapse > summary").evaluate_all(LOOK)


def test_each_state_carries_its_own_class(ui, ui_page):
    """A non-zero exit of a shell command is a result like any other and stays quiet."""
    box = mount(ui, ui_page, results(*(payload for payload, _ in STATES)))
    rows = box.locator(".obs-collapse")
    for i, (_payload, state) in enumerate(STATES):
        expect(rows.nth(i)).to_have_class(f"obs-collapse {state}".strip())


def test_a_held_row_is_louder_than_an_ordinary_one(ui, ui_page):
    """The rendered look and not the class, which a stylesheet can lose without a sign: colour,
    edge, ground and weight."""
    ok, held = _look(mount(ui, ui_page, results(OK, HELD)))
    for part in ("colour", "edge", "background"):
        assert held[part] != ok[part], f"a held row has the {part} of a successful one"
    assert held["weight"] > ok["weight"]


def test_a_malformed_call_and_a_timeout_read_in_the_warning_ink(ui, ui_page):
    """The summoning colour is for what waits on a PERSON, and neither does: the run mends its own
    arguments and plans around a deadline. A failure is told from both, and a solid edge from the
    dashed one of a call that got no verdict."""
    box = mount(ui, ui_page, results(USAGE, TIMEOUT, FAILED))
    for theme in ("dark", "light"):
        ui_page.evaluate("(t) => { document.documentElement.dataset.theme = t; }", theme)
        warn, summons = _token(ui_page, "--warn"), _token(ui_page, "--summons")
        assert warn != summons, "the two tokens cannot be told apart, so this proves nothing"
        usage, timeout, failed = _look(box)
        for row in (usage, timeout):
            assert (row["colour"], row["edge"]) == (warn, warn), (theme, row)
        assert (usage["style"], timeout["style"]) == ("solid", "dashed")
        assert failed["colour"] != warn, theme


def test_a_write_that_ran_its_script_reads_as_the_scripts_verdict(ui, ui_page):
    """The change landed, so the row means what the script riding on it said of it, with the script's
    output under the change's line. A change that did not land never ran its script, and says so."""
    box = mount(ui, ui_page, results(
        {"kind": "write_file", "path": "scripts/render.py", "bytes": 120,
         "then_script": {"kind": "script", "name": "render", "args": [], "exit": 1,
                         "stdout": "", "stderr": "Traceback: boom"}},
        {"kind": "edit_file", "path": "state/x.json", "replacements": 1, "bytes": 40,
         "then_script": {"kind": "script", "name": "check", "args": [], "exit": 0,
                         "stdout": "all 3 rows valid"}},
        {"kind": "edit_file", "path": "state/x.json", "error": "anchor not found",
         "then_script_skipped": "the edit_file did not land, so the script did not run"}))
    rows = box.locator(".obs-collapse")
    said = [("obs-error", ["then_script render → exit 1", "Traceback: boom"]),
            ("obs-ok", ["then_script check → exit 0", "all 3 rows valid"]),
            ("obs-error", ["[then_script NOT run]"])]
    for i, (state, words) in enumerate(said):
        expect(rows.nth(i)).to_have_class(f"obs-collapse {state}")
        for part in words:
            expect(rows.nth(i).locator(".obs")).to_contain_text(part)
