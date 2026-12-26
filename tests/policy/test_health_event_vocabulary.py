"""The health stream's vocabulary is the code's: every event and payload key a call site writes is
declared in `vocab.EVENTS`, and every declared event is written somewhere. A reader filters on that
table, so an undeclared event is written and read by nobody."""

from __future__ import annotations

import ast
import re
from typing import NamedTuple

import pytest

import tree_index
from rsched.health import vocab
from rsched.health.vocab import BLOCKED_EVENTS, EVENTS
from tree_index import Parsed, over

#: The keys every row carries; what an event declares in `fields` rides beside them.
COMMON = {"routine", "run_id", "detail"}


class Call(NamedTuple):
    """One `log_health_event` call: where it is, the event names it can write, the constant heads
    of an f-string name, the names its callers pass as `event=`, and its payload keys."""

    where: str
    names: frozenset[str]
    heads: frozenset[str]
    passed: frozenset[str]
    keys: frozenset[str]


def _literals(node: ast.AST) -> set[str]:
    """The strings a literal, or either arm of a conditional between two, evaluates to."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _literals(node.body) | _literals(node.orelse)
    return set()


def _is_writer(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call) or len(node.args) < 2:
        return False
    func = node.func
    return (func.attr if isinstance(func, ast.Attribute)
            else getattr(func, "id", "")) == "log_health_event"


@over(tree_index.SRC)
def _calls(file: Parsed) -> list[Call]:
    writers = [node for node in file.nodes if _is_writer(node)]
    if not writers:
        return []
    bound: dict[str, set[str]] = {}
    passed: set[str] = set()
    for node in file.nodes:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    bound.setdefault(target.id, set()).update(_literals(node.value))
        elif isinstance(node, ast.keyword) and node.arg == "event":
            passed |= _literals(node.value)
    found = []
    for node in writers:
        arg = node.args[1]
        heads: set[str] = set()
        if isinstance(arg, ast.JoinedStr):
            heads = {v.value for v in arg.values
                     if isinstance(v, ast.Constant) and isinstance(v.value, str)}
        names = bound.get(arg.id, set()) if isinstance(arg, ast.Name) else _literals(arg)
        found.append(Call(f"{file.rel}:{node.lineno}", frozenset(names), frozenset(heads),
                          frozenset(passed if getattr(arg, "id", "") == "event" else ()),
                          frozenset(kw.arg for kw in node.keywords if kw.arg)))
    return found


def _written() -> list[Call]:
    calls = [call for found in _calls().values() for call in found]
    assert len(calls) > 20, f"only {len(calls)} call sites read: the walk is broken, not the code"
    return calls


def _declared_for(call: Call) -> set[str]:
    """The declared events one call can write; empty when its name is a parameter."""
    return {name for name in EVENTS
            if name in call.names or any(name.startswith(head) for head in call.heads)}


def test_every_event_written_is_declared():
    unknown = {name for call in _written() for name in call.names | call.passed} - set(EVENTS)
    stray = {head for call in _written() for head in call.heads
             if not any(name.startswith(head) for name in EVENTS)}
    assert not unknown | stray, "health events written but absent from vocab.EVENTS"


def test_every_declared_event_is_written_somewhere():
    """A declared name nothing writes sends a reader after an event that cannot arrive."""
    written = {name for call in _written() for name in _declared_for(call) | call.passed}
    assert set(EVENTS) - written == set()


def test_every_payload_key_is_declared_for_the_event_it_rides_on():
    """A key no entry declares is read by nobody. A call whose event is a parameter is held to the
    keys declared anywhere; a `**payload` built elsewhere is out of this walk's sight."""
    anywhere = {key for event in EVENTS.values() for key in event.fields}
    undeclared = []
    for call in _written():
        names = _declared_for(call)
        declared = {key for name in names for key in EVENTS[name].fields} if names else anywhere
        undeclared += [f"{call.where}: `{key}` on {sorted(names) or 'an event'}"
                       for key in sorted(call.keys - COMMON - declared)]
    assert undeclared == []


def test_every_event_says_what_a_row_of_it_means():
    assert [name for name, event in EVENTS.items() if not event.doc.strip()] == []


def test_every_module_the_vocabulary_names_exists():
    """The text sends a reader to a module: one that has moved sends him nowhere."""
    text = (tree_index.SRC / "health" / "vocab.py").read_text(encoding="utf-8")
    assert vocab.__file__.endswith("health/vocab.py")
    named = {m for m in re.findall(r"\b((?:[a-z_]+/)+[a-z_]+)", text)
             if (tree_index.SRC / m.split("/")[0]).is_dir()}
    assert named, "no module path was read out of the vocabulary"
    assert [m for m in sorted(named) if not (tree_index.SRC / f"{m}.py").is_file()
            and not (tree_index.SRC / m).is_dir()] == []


@pytest.mark.parametrize("doc", ["architecture.md", "run-analytics.md"])
def test_a_document_that_counts_the_blocked_events_counts_them_right(doc):
    """Both documents write the number out and list the names, and a reader who counts more names
    than the figure cannot tell which half is stale."""
    text = (tree_index.ROOT / "docs" / doc).read_text(encoding="utf-8")
    claims = re.findall(r"(\d+)\s+(?:events that mean WORK THAT WAS DUE"
                        r"|health events record the opposite)", text)
    assert claims, f"{doc} states no count of the blocked-work events"
    assert {int(claim) for claim in claims} == {len(BLOCKED_EVENTS)}
    assert "`model_chain_exhausted`" in text
