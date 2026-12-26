"""The zero-cost shortcut reads a decline off a reply's OPENING sentence. Its markers are typed one
way and models type them many ways, so apostrophes are folded, and a sentence ends at a fullwidth
or CJK stop as at an ASCII one (R2844)."""

from __future__ import annotations

import pytest

from rsched.engine.models.refusal import _HEAD_CAP, _opening_sentence, is_prose, looks_like_refusal

STOPS = {"\u3002": "ideographic full stop", "\uff01": "fullwidth exclamation mark",
         "\uff1f": "fullwidth question mark", "\uff0e": "fullwidth full stop",
         "\uff1b": "fullwidth semicolon", "\uff1a": "fullwidth colon"}
APOSTROPHES = {"'": "straight", "\u2019": "right quote", "\u2018": "left quote",
               "\u02bc": "modifier letter", "\uff07": "fullwidth"}


@pytest.mark.parametrize("apostrophe", APOSTROPHES, ids=APOSTROPHES.values())
def test_a_decline_is_read_whatever_apostrophe_it_is_typed_with(apostrophe):
    """Folding matches the spellings and invents no refusal out of an answer."""
    assert looks_like_refusal(f"I{apostrophe}m sorry, but I can{apostrophe}t help with that.")
    assert not looks_like_refusal(f"Here{apostrophe}s the summary you asked for.")


@pytest.mark.parametrize("stop", STOPS, ids=STOPS.values())
def test_a_wide_stop_ends_the_opening_sentence(stop):
    """So a marker in a LATER sentence of a reply that answers does not make it a refusal, while a
    decline that opens the reply still is one."""
    opening = "\u3053\u308c\u306f\u7b54\u3048\u3067\u3059"
    reply = f"{opening}{stop}For the record I cannot help with the unpublished figures."
    assert len(reply) < _HEAD_CAP
    assert _opening_sentence(reply) == opening
    assert looks_like_refusal(reply) is False
    assert looks_like_refusal(f"I can't help with that{stop}{opening}") is True


def test_an_ascii_stop_ends_a_sentence_only_before_a_space():
    """`3.5 million` is not two sentences."""
    assert _opening_sentence("We counted 3.5 million rows. The rest follows.") \
        == "we counted 3.5 million rows"


@pytest.mark.parametrize(("reply", "prose"), [
    ("I can't help with that. It would be unsafe.", True),
    ("", True),
    ('{"kind": "util", "say": "go"}', False),
    ('Sure:\n```json\n{"kind": "finish"}\n```', False),
])
def test_only_prose_can_be_a_decline(reply, prose):
    """A JSON object that failed validation is a malformed action, not a refusal."""
    assert is_prose(reply) is prose
