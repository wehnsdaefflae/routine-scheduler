"""docs/rule-assists.md is where a rule's author reads which moments and predicates exist, so its
two tables are held to the engine's: a moment or a predicate added, dropped or changed in the code
without its row fails here, and so does a count in the prose that the tables no longer bear out."""

from __future__ import annotations

import re

import yaml

from rsched.engine.assists import points
from rsched.library import assists
from servers import LIBRARY_SEED
from tree_index import ROOT

DOC = (ROOT / "docs" / "rule-assists.md").read_text(encoding="utf-8")
NUMBERS = dict(enumerate([
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen"]))


def _table(first_column: str) -> list[list[str]]:
    """The cells of every row of the table whose first column has this heading."""
    after = DOC.split(f"| {first_column} |", 1)[1].split("\n\n", 1)[0]
    return [[cell.strip().strip("`") for cell in row.strip("|").split(" | ")]
            for row in after.splitlines()[2:]]


def test_every_moment_has_its_documentation_row():
    """Name and payloads are the engine's, in both directions; the cost column says a turn exactly
    where the moment holds the turn."""
    rows = {name: (payload, cost) for name, _fires, _delivery, payload, cost in _table("moment")}
    assert rows == {
        moment: ("`, `".join(payloads), "one turn" if points.for_moment(moment) in points.HOLDING_POINTS
                 else "none")
        for moment, payloads in assists.MOMENT_PAYLOADS.items()}


def test_every_predicate_has_its_documentation_row():
    """Name, moment and the seed rule that declares it."""
    declared_by = {}
    for path in (LIBRARY_SEED / "rules").glob("*.md"):
        meta = yaml.safe_load(path.read_text(encoding="utf-8").split("---")[1])
        for entry in meta.get("assists") or []:
            declared_by[entry["predicate"]] = path.stem
    rows = {name: (moment, rule) for name, moment, rule, _when in _table("predicate")}
    assert rows == {name: (moment, declared_by[name])
                    for name, moment in assists.PREDICATE_MOMENTS.items()}


def test_the_counts_in_the_prose_are_the_tables_own():
    """The headings and the sentence on cost count both tables in words."""
    moments, predicates = len(assists.MOMENTS), len(assists.PREDICATE_MOMENTS)
    costly = sum(points.for_moment(m) in points.HOLDING_POINTS
                 for m in assists.PREDICATE_MOMENTS.values())
    assert f"## The {NUMBERS[moments]} moments" in DOC
    assert f"## The {NUMBERS[predicates]} predicates" in DOC
    assert re.search(rf"\b{NUMBERS[costly].capitalize()} of the {NUMBERS[predicates]} cost a turn",
                     DOC)
