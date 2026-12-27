"""A settings section says when a change to it reaches the routine, and says what the engine does."""

from __future__ import annotations

from rsched.settings.configflow import CLASSIFICATION, LIVE, NEXT_RUN
from ui_helpers import unfold

#: section -> the config fields its controls write
PROMISES_THE_NEXT_RUN = {
    "permissions": ("permissions", "capabilities"),
    "general-rules": ("rules",),
    "fs-roots": ("fs_read_roots", "fs_write_roots"),
    "claim-screen": ("screen_claims",),
}
REACHES_A_LIVE_RUN = {
    "budgets": ("budgets",),
    "deliberation": ("deliberation",),
    "root-check": ("root_check",),
}

#: The words of every section, from its heading to the next one.
SECTION_WORDS = """() => Object.fromEntries([...document.querySelectorAll('h2[id^="sec-"]')].map((h) => {
  let words = '';
  for (let n = h.nextElementSibling; n && n.tagName !== 'H2'; n = n.nextElementSibling)
    words += ' ' + n.textContent;
  return [h.id.slice(4), words.replace(/\\s+/g, ' ')];
}))"""


def test_a_section_promises_the_next_run_only_for_what_waits_for_it(ui, ui_page):
    """The engine's own table decides which field a run already going adopts: a section that says
    `next run` holds none of those, and one that holds them does not say it."""
    ui_page.goto(f"{ui.url}/#/routine/uir")
    unfold(ui_page)
    words = ui_page.evaluate(SECTION_WORDS)
    for section, fields in PROMISES_THE_NEXT_RUN.items():
        assert "at the next run" in words[section].lower(), f"{section} does not say when"
        assert {CLASSIFICATION[f][0] for f in fields} == {NEXT_RUN}, section
    for section, fields in REACHES_A_LIVE_RUN.items():
        assert {CLASSIFICATION[f][0] for f in fields} == {LIVE}, section
        assert "at the next run" not in words[section].lower(), f"{section} promises too little"
