"""A ROUTE refuses while the daemon drains through ONE seam, `web/runs/draining.py`, and tells
the person so in ONE wording: a hand-rolled copy reads `draining` its own way — one read it
through a default, which ADMITS every message when the attribute is missing, the exact stranding
the refusal exists to prevent — and drifts from what the first copy says. The daemon itself owns
the flag and reads it wherever it must; this is about what a request is answered with."""

from __future__ import annotations

import ast

from tree_index import SRC, Parsed, over

SEAM = "web/runs/draining.py"

#: The sentence a person is shown. It lives in the seam and nowhere else; a second copy is how
#: one of them stops saying NOT saved.
NOT_SAVED = "your message was NOT saved"


def _in_web(file: Parsed) -> bool:
    return file.path.relative_to(SRC).as_posix().startswith("web/")


@over(SRC)
def _reads_draining(file: Parsed) -> bool:
    """Reads the flag OFF an object — importing the seam or naming it in prose is not that."""
    return _in_web(file) and any(
        isinstance(n, ast.Attribute) and n.attr == "draining" for n in file.nodes)


@over(SRC)
def _spells_the_wording(file: Parsed) -> bool:
    return NOT_SAVED in file.text


def test_one_route_seam_turns_the_draining_flag_into_a_refusal():
    readers = sorted(p.relative_to(SRC).as_posix() for p, hit in _reads_draining().items() if hit)
    assert readers == [SEAM], "call draining.refuse_while_draining(request, detail)"


def test_only_the_seam_spells_what_the_person_is_told():
    sites = sorted(p.relative_to(SRC).as_posix() for p, hit in _spells_the_wording().items() if hit)
    assert sites == [SEAM], "import draining.NOT_SAVED, or UNSAVED for another reason"
