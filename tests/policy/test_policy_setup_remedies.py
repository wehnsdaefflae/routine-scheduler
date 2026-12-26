"""Every gap the setup surface can report says what settles it: a row that costs the run something
carries a `fix`, and each kind of `fix` has its words and its panel. Read off the emitters' source,
because a row type added without one looks finished on every page that does not happen to show it."""

import ast
import re

from rsched.setup.remedies import REMEDIES
from tree_index import SRC, Parsed, over, static_texts

#: A kind in the console's map from a remedy to the panel that performs it.
_FIX_MAP = re.compile(r"^const FIX = \{\n(.*?)^\};", re.MULTILINE | re.DOTALL)


@over(SRC)
def _rows(file: Parsed) -> list[tuple[str, str, ast.expr | None]]:
    """Each surface row one file emits: where, its severity, its `fix`."""
    if "/setup/" not in file.rel:
        return []
    return [(f"{file.rel}:{call.lineno}", ast.unparse(call.args[2]),
             next(iter([*call.args[5:6], *(k.value for k in call.keywords if k.arg == "fix")]),
                  None))
            for call in file.nodes
            if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "node"]


def _emitted() -> list[tuple[str, str, ast.expr | None]]:
    rows = [row for found in _rows().values() for row in found]
    assert len(rows) > 10, "the scan no longer sees the emitters"
    return rows


def test_every_row_that_costs_the_run_something_carries_a_remedy():
    assert [where for where, severity, fix in _emitted()
            if ("BLOCKS" in severity or "INTERRUPTS" in severity) and fix is None] == []


def test_every_kind_of_remedy_has_its_words_and_its_panel():
    """The terminal says it and the page links to it. A kind missing from either leaves its reader
    with a gap and no way out; one nothing emits settles a gap that cannot occur."""
    kinds = {value.value for _, _, fix in _emitted() if fix is not None
             for d in ast.walk(fix) if isinstance(d, ast.Dict)
             for key, value in zip(d.keys, d.values, strict=True)
             if getattr(key, "value", None) == "kind"}
    assert kinds == {kind.split(":", 1)[0] for kind in REMEDIES}
    (body,) = _FIX_MAP.findall(static_texts(".js")["views/routine/remedies.js"])
    assert kinds == set(re.findall(r"^  (\w+):", body, re.MULTILINE))
