"""What a run READS uses the current vocabulary and carries no internal id, date or history:
a retired word names an action that does not exist, and an id is nothing a run can act on.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from pathlib import Path

import pytest

import tree_index
from rsched.engine.actions.retiredkinds import RETIRED
from tree_index import SRC

DOC = tree_index.ROOT / "docs" / "prompt-anatomy.md"

#: Kind names an ordinary sentence also uses, so only the spelling of an ACTION counts:
#: `task` in backticks, or kind=task.
_AS_A_KIND = "|".join(["task", *sorted(RETIRED)])

BANNED: dict[str, re.Pattern[str]] = {
    "retired word (a child run is the one concept, `child` the one kind)": re.compile(
        r"\bspawn(?:s|ed|ing)?\b|\bsub-?tasks?\b|\bsub-?workflows?\b|\bsub-?runs?\b"
        r"|\bsub-?routines?\b", re.IGNORECASE),
    "retired kind": re.compile(rf"`(?:{_AS_A_KIND})`|\bkind=(?:{_AS_A_KIND})\b"),
    "internal id": re.compile(r"\b[A-Z]\d{2,4}\b"),
    "date": re.compile(r"\b20\d\d-\d\d-\d\d\b"),
    "history": re.compile(r"\bused to\b|\bsince version\b|\b(?:before|since|until) v?\d+\.\d",
                          re.IGNORECASE),
}

#: (module, the text around the match) -> why it is content: an EXAMPLE of a format the model
#: is asked to write.
EXAMPLES: dict[tuple[str, str], str] = {
    ("engine/actions/schema/reportfields.py", "are replying to, like R123"): "a report id's shape",
    ("engine/actions/schema/reportfields.py", "'settles' takes report ids like R123"):
        "a report id's shape",
    ("engine/actions/schema/reportfields.py", "'supersedes' takes report ids like R123"):
        "a report id's shape",
    ("engine/memory/memfields.py", "'operator-verified 2026-10-02'"): "how an INDEX line renders",
}

# Scanned: the string literals of every module under `engine/` and of every other module the guide
# names as an emitter. Docstrings and comments are `test_prose_history.py`'s: no run reads them.

#: Floors on the scan itself: one that stops finding modules or strings must not pass.
MIN_NAMED_OUTSIDE_ENGINE = 15
MIN_STRINGS = 2000


def _named_modules() -> set[Path]:
    """The modules the guide names, a path inside `engine/` written short included."""
    named = set()
    for rel in re.findall(r"`([a-z_]+(?:/[a-z_]+)+\.py)`", DOC.read_text(encoding="utf-8")):
        named |= {p for p in (SRC / rel, SRC / "engine" / rel) if p.is_file()}
    return named


def _sources() -> list[Path]:
    return sorted(_named_modules() | set((SRC / "engine").rglob("*.py")))


def _prose(nodes: Iterable[ast.AST]) -> list[tuple[int, str]]:
    """`(line, text)` of every string literal that reads as prose. An f-string is one text with
    `{}` for each value; a literal without a space is data (a key, a moment's name).
    """
    nodes = tuple(nodes)
    skip = {id(n.value) for n in nodes if isinstance(n, ast.Expr)}
    for node in nodes:
        if isinstance(node, ast.JoinedStr):
            skip |= {id(part) for part in node.values}
    out = []
    for node in nodes:
        if id(node) in skip:
            continue
        if isinstance(node, ast.JoinedStr):
            text = "".join(str(part.value) if isinstance(part, ast.Constant) else "{}"
                           for part in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        else:
            continue
        if " " in text.strip():
            out.append((node.lineno, text))
    return out


@tree_index.over(SRC)
def _strings(file: tree_index.Parsed) -> list[tuple[int, str]]:
    return _prose(file.nodes)


def _findings(module: str, prose: list[tuple[int, str]]) -> list[str]:
    kept = [text for (mod, text) in EXAMPLES if mod == module]
    found = []
    for line, text in prose:
        judged = text
        for example in kept:
            judged = judged.replace(example, "")
        found += [f"{module}:{line} {what}: …{judged[max(0, m.start() - 50):m.end() + 30]}…"
                  for what, pattern in BANNED.items() for m in pattern.finditer(judged)]
    return found


def test_no_string_a_run_reads_carries_a_retired_word_an_id_or_a_date():
    bad, strings = [], 0
    for path in _sources():
        prose = _strings()[path]
        strings += len(prose)
        bad += _findings(path.relative_to(SRC).as_posix(), prose)
    assert strings >= MIN_STRINGS, f"the scan read only {strings} strings — widen it"
    assert bad == [], (
        "a run reads these. Name what exists now and drop the id, the date or the history; an "
        "EXAMPLE of a format goes into EXAMPLES with its reason:\n" + "\n".join(bad))


def test_the_guide_names_the_emitters_outside_the_engine():
    outside = {p for p in _named_modules() if SRC / "engine" not in p.parents}
    assert len(outside) >= MIN_NAMED_OUTSIDE_ENGINE, sorted(outside)
    assert SRC / "permissions" / "grantpolicy.py" in outside


@pytest.mark.parametrize(("module", "example"), sorted(EXAMPLES))
def test_every_kept_example_is_still_in_its_module(module, example):
    prose = _strings()[SRC / module]
    assert any(example in text for _line, text in prose), "gone from the source — drop the entry"


@pytest.mark.parametrize("literal", [
    '"Use spawn for work inside this run."',
    '"a sub-workflow cannot ask"',
    '"(subrun — no digest)"',
    '"this was `task` once"',
    '"reach it with kind=llm now"',
    '"the run was boxed in (R404)"',
    'f"build mismatch (F677): the held {name}"',
    '"a standing rule, 2026-08-05."',
    '"it used to be a kind"',
    '"named otherwise before 0.416.0"',
])
def test_the_scan_catches_each_shape(literal):
    assert _findings("engine/x.py", _prose(ast.walk(ast.parse(f"SAID = {literal}\n"))))


@pytest.mark.parametrize("source", [
    '"""A docstring naming F677 and a subtask."""\n',
    'MOMENT = "spawn"\n',
    'SAID = "the task is the instruction; decide what matters"\n',
])
def test_the_scan_leaves_what_no_run_reads_and_ordinary_words(source):
    assert _findings("engine/x.py", _prose(ast.walk(ast.parse(source)))) == []
