"""Before the middle of the context is archived, the run is warned one turn ahead and told where
to keep what it still needs. Only while there is a turn of slack, and once."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.engine.context.compaction import window_ceiling_tokens
from rsched.engine.prompt.window import _warn_before_eviction

REF = SimpleNamespace(context_tokens=400_000, max_tokens=8_000)
CEILING = window_ceiling_tokens(REF.context_tokens, REF.max_tokens)


def _loop():
    return SimpleNamespace(
        _evict_warned=False, messages=[],
        ctx=SimpleNamespace(transcript=SimpleNamespace(event=lambda *_a, **_k: None)))


@pytest.mark.parametrize(("fill", "warned"), [(0.5, True), (0.99, False)],
                         ids=["slack left", "at the ceiling"])
def test_the_warning_needs_a_turn_of_slack(fill, warned):
    """Compaction runs at a fraction of the window, which leaves room to defer it by a turn. At
    the hard ceiling there is none, and a warning that overflowed the window would cost the run
    the turns it was protecting."""
    loop = _loop()
    assert _warn_before_eviction(loop, CEILING * fill, REF) is warned
    assert len(loop.messages) == warned
    if warned:
        note = loop.messages[0]["content"]
        assert "about to be ARCHIVED" in note
        assert "Retention is positional, not semantic" in note
        assert "`note`" in note and "memory_write" in note
        assert "LEDGER" not in note, "the engine writes that file"


def test_the_warning_is_given_once_per_run():
    """The next time the threshold is met, the archive happens."""
    loop = _loop()
    assert _warn_before_eviction(loop, CEILING * 0.5, REF) is True
    assert _warn_before_eviction(loop, CEILING * 0.5, REF) is False
    assert len(loop.messages) == 1
