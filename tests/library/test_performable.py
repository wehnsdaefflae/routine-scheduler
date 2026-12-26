"""What a rule may have the engine perform: the closed list of kinds, the shape of each, and the
reason every other kind is refused while the rule is being written."""

from __future__ import annotations

import pytest

from rsched.core.actionkinds import KINDS
from rsched.core.schema_guard import validate
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.validate import KIND_FIELDS, validate_action
from rsched.library.assists import normalize_assists
from rsched.library.performable import NEVER, PERFORMABLE
from rsched.lint.documents import lint_rule_text

#: One full example per performable kind, every field it may carry in it.
EXAMPLES = {
    "read_rule": {"name": "ask-policy"},
    "read_file": {"path": "state/x.md", "start_line": 1, "max_lines": 20},
    "script": {"name": "check", "args": ["--all"], "timeout_s": 30},
    "util": {"name": "websearch", "args": ["q"], "timeout_s": 30},
}


def _problems(perform, **over) -> list[str]:
    entry = {"id": "a", "moment": "observation", "predicate": "repeated-failure",
             "payload": "action", "line": "read what it found", "perform": perform, **over}
    if perform is None:
        del entry["perform"]
    return normalize_assists([entry], rule="r")[1]


def test_every_kind_is_either_performable_or_refused_with_a_reason():
    """A new kind is a decision somebody makes, never a default."""
    assert set(PERFORMABLE) | set(NEVER) == set(KINDS)
    assert not set(PERFORMABLE) & set(NEVER)
    assert set(PERFORMABLE) == {"read_rule", "read_file", "script", "util"}


@pytest.mark.parametrize("kind", PERFORMABLE)
def test_a_performable_kind_takes_fields_the_engine_accepts(kind):
    """The library cannot import the engine's schema, so its own table is held to it here."""
    required, optional = PERFORMABLE[kind]
    assert {*required, *optional} == set(EXAMPLES[kind])
    assert {*required, *optional} <= {f for fields in KIND_FIELDS[kind] for f in fields}
    action = {"kind": kind, **EXAMPLES[kind]}
    assert _problems(action) == []
    emitted = {"say": "why", **action}
    assert validate(emitted, ACTION_SCHEMA) == [] and validate_action(emitted) == []


@pytest.mark.parametrize("kind", NEVER)
def test_every_other_kind_is_refused_when_the_rule_is_written(kind):
    [problem] = _problems({"kind": kind})
    assert f"kind={kind} is never performed" in problem and NEVER[kind] in problem


@pytest.mark.parametrize(("perform", "said"), [
    (None, "must be a mapping"),
    ({"kind": "conquer"}, "names no action kind"),
    ({"kind": "script"}, "needs a non-empty 'name'"),
    ({"kind": "script", "name": "x", "args": "--all"}, "list of strings"),
    ({"kind": "script", "name": "x", "args": [5]}, "list of strings"),
    ({"kind": "script", "name": "x", "timeout_s": "9"}, "whole number"),
    ({"kind": "read_rule", "name": 7}, "must be a string"),
    ({"kind": "script", "name": "x", "background": True}, "do not belong"),
    ({"kind": "script", "name": "x", "say": "s"}, "do not belong"),
    ({"kind": "script", "name": "x", "remind": {}}, "do not belong"),
])
def test_a_malformed_action_is_refused_with_what_is_wrong(perform, said):
    [problem] = _problems(perform)
    assert said in problem


def test_the_action_and_its_payload_come_together_and_only_where_a_turn_follows():
    """`perform:` under another payload would be silently ignored; at a moment that holds, or
    after the run, there is nobody to read a result."""
    action = {"kind": "read_rule", "name": "x"}
    assert "needs payload `action`" in _problems(action, payload="remind")[0]
    for moment, predicate in (("pre-action", "uncheckpointed-repo-write"),
                              ("run-end", "children-killed-at-end"),
                              ("restart", "work-cut-by-daemon-exit")):
        assert "carries" in _problems(action, moment=moment, predicate=predicate)[0]


def test_the_library_linter_says_the_same_thing():
    text = """---
effect:
  with: the run does the thing deliberately, before anything ships
  without: the run skips the thing and ships whatever it had
  when: before any change that ships
assists:
  - id: a
    moment: observation
    predicate: repeated-failure
    payload: action
    line: l
    perform: {kind: ask_user, question: "shall I?"}
tags: [a, b, c]
---
# rule: r — s

- Body.
"""
    [problem] = lint_rule_text(text, filename="r.md")
    assert "kind=ask_user is never performed" in problem and "a person" in problem
