"""A `kind` that is not a string — a list, an object — is an unknown kind, never a crash."""

from __future__ import annotations

import pytest

from rsched.engine.actions.validate import normalize_action, validate_action


@pytest.mark.parametrize("kind", [["util"], {"name": "util"}, 3, None])
def test_a_kind_that_is_not_a_string_is_refused_as_unknown(kind):
    """The kind table is keyed by string, so a list or an object for `kind` made the lookup raise
    `TypeError: unhashable type` in the normalizer AND the validator — an engine error where a
    malformed reply owes the run one schema retry. Both now leave the action as written and the
    validator names the kind as unknown, exactly as it always did for a number.
    """
    action = {"say": "x", "kind": kind, "name": "list"}
    assert normalize_action(dict(action)) == action
    assert validate_action(action) == [f"unknown kind {kind!r}"]
