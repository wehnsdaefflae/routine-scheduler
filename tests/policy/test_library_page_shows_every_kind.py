"""The Library page shows every kind of document the library payload carries: one with no section of
its own, or missing from the counts at the top, is a kind nobody sees."""

from __future__ import annotations

import pytest

from tree_index import static_texts


@pytest.mark.parametrize("kind", ["workflows", "rules", "permissions", "playbooks", "utils",
                                  "reminders"])
def test_the_library_page_has_a_section_and_a_count_for(kind):
    """The count is also the jump to the section, which is the only way into a long catalogue."""
    scripts = static_texts(".js")
    assert f"data.{kind}" in scripts["views/library/catalogue.js"]
    page = scripts["views/library/page.js"]
    counts = page[page.index("const COUNTS = ["):]
    assert f'"{kind}"' in counts[:counts.index("];")]
