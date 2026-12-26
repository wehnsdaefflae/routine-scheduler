"""Which actions may carry `background: true`, and which call a `kill` addresses. Only a read or a
fetch may be deferred: a later action must never read state a deferred write has not performed
yet. The action schema strips an undeclared field without a word, so every check here goes through
normalisation first, as a reply does."""

import pytest

from rsched.core.actionkinds import BACKGROUNDABLE_KINDS, KINDS
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.validate import KIND_FIELDS, normalize_action, validate_action
from rsched.engine.background.calls import STOPPABLE_KINDS

NOT_BACKGROUNDABLE = [k for k in KINDS if k not in BACKGROUNDABLE_KINDS]


def _flagged(kind: str) -> dict:
    """A complete action of `kind`, flagged and normalised."""
    action = {"say": "x", "kind": kind, "background": True}
    for field in KIND_FIELDS[kind][0]:
        action[field] = 1 if field == "n" else "x"
    if kind == "finish":
        action["summary"] = "a summary long enough to pass the finish gate's length floor"
    return normalize_action(action)


@pytest.mark.parametrize("kind", BACKGROUNDABLE_KINDS)
def test_every_backgroundable_kind_accepts_the_flag(kind):
    """The flag survives normalisation and the action is valid with it. Stripped, the call would
    run synchronously while the model believes it was deferred."""
    action = _flagged(kind)
    assert action.get("background") is True
    assert not [p for p in validate_action(action) if "background" in p]


@pytest.mark.parametrize("kind", NOT_BACKGROUNDABLE)
def test_a_kind_that_may_not_defer_is_refused_once_with_the_reason(kind):
    """The refusal teaches the rule, and the generic stray-field complaint does not say it a
    second time in a list of allowed names."""
    action = _flagged(kind)
    assert action.get("background") is True, "the flag was dropped before validation saw it"
    problems = validate_action(action)
    assert any("cannot run in the background" in p for p in problems), problems
    assert any("only a read or a fetch may be deferred" in p for p in problems), problems
    assert not any("do not belong to kind=" in p for p in problems), problems


@pytest.mark.parametrize("kind", [
    "write_file", "edit_file", "memory_write", "delete", "move", "mkdir", "write_util",
    "write_rule", "finish", "ask_user", "report", "child", "wait", "kill"])
def test_no_write_and_no_control_kind_is_backgroundable(kind):
    """A later action must never read state a deferred write has not performed yet, and a kind
    that steers the run cannot happen beside it."""
    assert kind in KINDS and kind not in BACKGROUNDABLE_KINDS


def test_an_unflagged_action_is_unaffected():
    """Without the flag nothing about an action changes, for a deferrable kind or another."""
    assert validate_action(normalize_action(
        {"say": "x", "kind": "write_file", "path": "p", "content": "c"})) == []
    assert validate_action(normalize_action({"say": "x", "kind": "util", "name": "websearch"})) == []


def test_a_kill_addresses_exactly_one_namespace():
    """A child is addressed by `n` and a background call by `handle`: each alone is valid,
    and neither and both are refused naming what to drop. An undeclared `handle` would be
    stripped, so a kill by handle would arrive here as a bare one."""
    assert validate_action(normalize_action({"say": "x", "kind": "kill", "n": 1})) == []
    assert validate_action(normalize_action(
        {"say": "x", "kind": "kill", "handle": "bg1"})) == []

    both = validate_action(normalize_action(
        {"say": "x", "kind": "kill", "n": 1, "handle": "bg1"}))
    assert any("never both" in p for p in both), both

    neither = validate_action(normalize_action({"say": "x", "kind": "kill"}))
    assert any("'handle'" in p and "'n'" in p for p in neither), neither


def test_the_stoppable_kinds_are_the_ones_run_as_a_subprocess():
    """`process.run_jailed` is the only wait that polls a cancel and ends a process group. Any
    other kind runs inside the interpreter, where claiming its work was stopped would be false."""
    assert set(STOPPABLE_KINDS) == {"util", "script", "shell"}
    assert set(STOPPABLE_KINDS) <= set(BACKGROUNDABLE_KINDS)


def test_the_handle_field_says_what_a_cancel_stops():
    """The field's description is all a run reads when it decides to cancel, so it names every
    kind whose work really ends, says that a read's does not, and says the spend still books."""
    text = ACTION_SCHEMA["properties"]["handle"]["description"]
    assert "bg1" in text, "it must show a handle's shape"
    for kind in STOPPABLE_KINDS:
        assert f"`{kind}`" in text
    low = text.lower()
    assert "terminated" in low and "interpreter" in low and "only the delivery stops" in low
    assert "still books" in low
