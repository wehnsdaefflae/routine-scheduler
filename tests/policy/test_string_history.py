"""No internal id and no date in a line a person or a run reads. A finding id means nothing to
the operator, and the day something broke is the commit message's; a comment may point at an id
(`tests/policy/test_prose_history.py` holds the dates in prose). This covers every module; what a
run reads is held to more by `tests/policy/test_model_facing_words.py`.
"""

import ast
import re

import tree_index

#: A finding or decision id in brackets (`F123` standing alone is the vocabulary of report ids),
#: or an ISO date.
MARKER = re.compile(r"\([FDR]\d{1,4}\b|\b20\d\d-\d\d-\d\d\b")

#: module -> how many markers its strings hold, each with what it is: content, never history.
HELD = {
    "endpoints/wire/anthropic_api.py": 1,          # the provider's API version, a wire constant
    "engine/memory/memfields.py": 1,               # an example value
}


@tree_index.over(tree_index.SRC)
def _markers(file: tree_index.Parsed) -> int:
    """The markers in the string literals the code uses, docstrings left out."""
    prose = {id(n.value) for n in file.nodes
             if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    return sum(len(MARKER.findall(n.value)) for n in file.nodes
               if isinstance(n, ast.Constant) and isinstance(n.value, str)
               and id(n) not in prose)


def test_no_string_the_code_uses_carries_an_internal_id_or_a_date():
    found = {p.relative_to(tree_index.SRC).as_posix(): n for p, n in _markers().items() if n}
    assert found == HELD, "say it in words; the id or the date goes in a comment or the commit"
