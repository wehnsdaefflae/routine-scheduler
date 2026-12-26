"""A console module imports every function of another module that it calls. `static/` is no-build, so
a missing import is a ReferenceError in the browser and nowhere else."""

from __future__ import annotations

import re

from class_survey import js_code
from static_exports import exported
from tree_index import static_texts


def _unbound_calls(code: str, names: set[str]) -> set[str]:
    """The `names` this module calls while nothing in it binds them: no import, declaration,
    parameter or method of that name."""
    called = names & set(re.findall(r"(?<![\w.$])(\w+)\(", code))
    without_calls = re.sub(r"(?<![\w.$])(?<!function )\w+\((?![^()]*\)\s*\{)", "", code)
    return {name for name in called if not re.search(rf"\b{name}\b", without_calls)}


def test_a_module_that_calls_an_exported_function_binds_it():
    modules = {rel: js_code(text) for rel, text in static_texts(".js").items()}
    names = set().union(*(exported(code) for code in modules.values()))
    assert len(names) > 100, "the reader found almost no exports"
    unbound = {rel: sorted(found) for rel, code in modules.items()
               if (found := _unbound_calls(code, names))}
    assert not unbound, f"called without an import: {unbound}"
