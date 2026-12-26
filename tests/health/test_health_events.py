"""The health stream's VOCABULARY is machine-checked against what the code emits."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from rsched.health import vocab

SRC = Path(vocab.__file__).parents[1]
#: The keys every row carries; what an event declares in `fields` is what rides beside them.
COMMON = {"routine", "run_id", "detail"}


def _documented() -> set[str]:
    """`vocab.EVENTS` — the list a reader builds a filter from."""
    return set(vocab.EVENTS)


def _literal_strings(node: ast.AST) -> set[str]:
    """The string constants one simple expression can evaluate to — a literal, or either arm of
    a conditional between two (`"run_canceled" if user_cancel else "orphaned_run"`)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _literal_strings(node.body) | _literal_strings(node.orelse)
    return set()


def _emitted() -> set[str]:
    """Every event name reachable at a `log_health_event` call site in src/rsched."""
    names: set[str] = set()
    prefixes: set[str] = set()
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        bound: dict[str, set[str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        bound.setdefault(target.id, set()).update(_literal_strings(node.value))
            elif isinstance(node, ast.keyword) and node.arg == "event":
                bound.setdefault("event", set()).update(_literal_strings(node.value))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if called != "log_health_event" or len(node.args) < 2:
                continue
            arg = node.args[1]
            if isinstance(arg, ast.Name):
                names |= bound.get(arg.id, set())
            elif isinstance(arg, ast.JoinedStr):
                prefixes |= {v.value for v in arg.values
                             if isinstance(v, ast.Constant) and isinstance(v.value, str)}
            else:
                names |= _literal_strings(arg)
    assert names, "no log_health_event call sites found — the walker is broken, not the code"
    return names | prefixes


def test_every_emitted_event_is_in_the_documented_vocabulary():
    documented = _documented()
    unknown = {n for n in _emitted()
               if n not in documented and not any(d.startswith(n) for d in documented)}
    assert not unknown, (
        f"health events emitted but absent from vocab.EVENTS: "
        f"{sorted(unknown)} — every reader filters on that list, so an undocumented event "
        f"is written and read by nobody")


def test_the_documented_vocabulary_is_not_a_wish_list():
    """The other direction, loosely: a documented name nothing emits is a reader chasing an
    event that cannot arrive. Family names (`lane_chain_done`) are emitted through an f-string,
    so a documented name counts as emitted when an emitted prefix covers it."""
    emitted = _emitted()
    orphaned = {d for d in _documented()
                if d not in emitted and not any(d.startswith(e) for e in emitted)}
    assert not orphaned, f"documented health events nothing emits: {sorted(orphaned)}"


def test_every_event_says_what_a_row_of_it_means():
    """A name with no meaning beside it is a filter nobody can decide to build."""
    undocumented = sorted(name for name, event in vocab.EVENTS.items() if not event.doc.strip())
    assert not undocumented, f"vocab.EVENTS entries with no `doc`: {undocumented}"


def _candidates(arg: ast.AST, assigned: dict[str, set[str]]) -> set[str]:
    """The vocabulary names one call's event argument can be: its literals, a name ASSIGNED in
    the same file, or every name an f-string's constant prefix covers. Empty when the argument
    is a parameter, which this walk cannot follow to its callers."""
    if isinstance(arg, ast.Name):
        found = assigned.get(arg.id, set())
    elif isinstance(arg, ast.JoinedStr):
        heads = [v.value for v in arg.values
                 if isinstance(v, ast.Constant) and isinstance(v.value, str)]
        found = {name for name in vocab.EVENTS if any(name.startswith(h) for h in heads)}
    else:
        found = _literal_strings(arg)
    return found & set(vocab.EVENTS)


def test_every_payload_key_a_call_site_passes_is_declared_for_its_event():
    """The structured keys are part of the vocabulary: a key written under a name whose entry
    does not declare it is read by nobody, exactly like an undeclared event. A call whose event
    cannot be resolved is held to the keys the vocabulary declares anywhere, and a `**payload`
    built elsewhere is out of this walk's sight."""
    anywhere = {key for event in vocab.EVENTS.values() for key in event.fields}
    undeclared: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assigned: dict[str, set[str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        assigned.setdefault(target.id, set()).update(_literal_strings(node.value))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or len(node.args) < 2:
                continue
            func = node.func
            called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if called != "log_health_event":
                continue
            names = _candidates(node.args[1], assigned)
            declared = ({key for name in names for key in vocab.EVENTS[name].fields}
                        if names else anywhere)
            undeclared += [
                f"{path.relative_to(SRC)}:{node.lineno}: `{kw.arg}` on {sorted(names) or 'an event'}"
                for kw in node.keywords
                if kw.arg is not None and kw.arg not in COMMON and kw.arg not in declared]
    assert not undeclared, (
        "payload keys no `vocab.EVENTS` entry declares for the event they ride on:\n  "
        + "\n  ".join(undeclared))


def test_every_module_an_event_names_exists():
    """The text sends a reader to a module: one that has moved sends him nowhere."""
    text = Path(vocab.__file__).read_text(encoding="utf-8")
    named = {m for m in re.findall(r"\b((?:[a-z_]+/)+[a-z_]+)", text)
             if (SRC / m.split("/")[0]).is_dir()}
    assert named, "no module path was read out of the vocabulary"
    gone = {m for m in named if not (SRC / f"{m}.py").is_file() and not (SRC / m).is_dir()}
    assert not gone, gone
