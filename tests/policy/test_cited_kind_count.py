"""How many action kinds the engine says it has, where its prose names the number, is how many there
are: a count written by hand is right only until the next kind."""

import re

from rsched.core.actionkinds import KINDS
from rsched.engine.actions import kindsurface


def test_kindsurface_cites_the_real_number_of_kinds():
    cited = [int(n) for pair in re.findall(r"of the (\d+) kinds|all (\d+) in the schema",
                                           kindsurface.__doc__ or "") for n in pair if n]
    assert cited, "kindsurface's docstring cites no kind count, so this check has no subject"
    assert set(cited) == {len(KINDS)}
