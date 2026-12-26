"""An action the engine performed for a rule reads as the rule's: named with its rule, outside
every turn of the run's, and refused ones saying they did not happen."""

from playwright.sync_api import expect

_FIXTURE = """async (events) => {
  const {createTranscript} = await import('/static/components/transcript/transcript.js');
  const box = document.createElement('div');
  box.id = 'performed-box';
  document.body.append(box);
  const t = createTranscript(box, {isLive: () => true, slug: 'uir'});
  for (const ev of events) t.add(ev);
}"""


def _mark(action):
    return {"assists": ["look-first/act"],
            "hook_action": {"by": "look-first/act", "point": "turn-boundary", "action": action,
                            "line": "[RULE look-first — it failed twice] read what it found"}}


_EVENTS = [
    {"type": "assistant_action", "turn": 1, "ts": "2026-10-30T00:00:00Z",
     "payload": {"kind": "util", "name": "example", "say": "a fixture turn"}},
    {"type": "observation", "turn": 1, "ts": "2026-10-30T00:00:01Z",
     "payload": {"kind": "util", "name": "example", "exit": 0, "stdout": "the turn's own result"}},
    {"type": "observation", "ts": "2026-10-30T00:00:02Z",
     "payload": {"kind": "script", "name": "check", "exit": 0, "stdout": "two broken links",
                 **_mark("script:check --all")}},
    {"type": "observation", "ts": "2026-10-30T00:00:03Z",
     "payload": {"kind": "hook_action", "error": "this routine's permissions do not cover it",
                 **_mark("util:discord read")}},
]


def test_a_performed_action_names_its_rule_and_belongs_to_no_turn(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.evaluate(_FIXTURE, _EVENTS)
    box = ui_page.locator("#performed-box")

    ran = box.locator('[data-performed="ran"]')
    expect(ran).to_contain_text("the engine performed script:check --all")
    expect(ran.locator('a[href="#/library/rule/look-first"]')).to_be_visible()
    refused = box.locator('[data-performed="refused"]')
    expect(refused).to_contain_text("the engine did NOT perform util:discord read")
    expect(box).to_contain_text("not performed — this routine's permissions do not cover it")
    expect(box).not_to_contain_text("FAILED")
    # the run's one turn keeps its own result, and neither row stands in its card
    cards = box.locator(".turn")
    expect(cards).to_have_count(3)
    expect(cards.first).to_contain_text("the turn's own result")
    expect(cards.first.locator("[data-performed]")).to_have_count(0)
