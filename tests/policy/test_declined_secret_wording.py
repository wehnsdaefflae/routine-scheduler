"""A declined secret means two things on purpose: the engine refuses for a call it chose to make and
withholds for a call the run chose. Each site that applies one half, and each page that tells a
reader what a decline does, states both, so neither reads as a slip to correct (D213)."""

from __future__ import annotations

import pytest

from rsched.engine.asks import exposure
from rsched.engine.files import mediaops
from tree_index import ROOT

SITES = {
    "engine/files/mediaops.vision_describe": lambda: mediaops.vision_describe.__doc__,
    "engine/asks/exposure": lambda: exposure.__doc__,
    "docs/sandboxing.md": lambda: (ROOT / "docs/sandboxing.md").read_text(encoding="utf-8"),
    "docs/rules-permissions.md":
        lambda: (ROOT / "docs/rules-permissions.md").read_text(encoding="utf-8"),
}


@pytest.mark.parametrize("site", SITES)
def test_the_two_meanings_are_stated_where_a_reader_meets_one(site):
    text = SITES[site]() or ""
    assert "refuses for calls IT chose" in text and "D213" in text
