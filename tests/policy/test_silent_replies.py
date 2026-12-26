"""Every module that buys a completion from an endpoint can tell a silent model from one that answered:
it consults `Completion.is_empty()` where it calls, or goes through `endpoints/subcall`, which does."""

from __future__ import annotations

import ast

from tree_index import SRC, Parsed, over

#: Callers for which an empty reply is no failure: the seam every call passes through, which hands
#: back what it got, and the Settings probe, which measures the transport.
SILENCE_IS_AN_ANSWER = {"endpoints/instrument.py", "web/settings/endpoint_probe.py"}


@over(SRC)
def _calls(file: Parsed) -> set[str]:
    """Which of the two method names this file calls."""
    return {n.func.attr for n in file.nodes
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr in ("complete", "is_empty")}


def test_every_buyer_of_a_completion_can_name_silence():
    buys = {p.relative_to(SRC).as_posix(): calls for p, calls in _calls().items()
            if "complete" in calls}
    undecided = {path for path, calls in buys.items() if "is_empty" not in calls}
    assert undecided == SILENCE_IS_AN_ANSWER, (
        "ask through `endpoints.subcall.subcall`, or say what an empty reply means here")
