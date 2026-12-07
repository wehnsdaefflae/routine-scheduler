"""The recipe VERDICT a scripted finish carries, and the builders that write it.

Its own module because `tests/conftest.py` is over the house's 350-line bar and may only
shrink (`tests/size_ratchet.json`), and `conftest` re-exports `finish` from here because 212
test modules import it from there.

Why a test fixture answers the ask at all: the finish gate's `recipe_verdict` rung defers a
finish whose summary never answers D200's ask, which every routine run's FINISH block carries.
The scripted endpoint is a fake MODEL reading that same prompt, so it answers it the way a
complying run does — once, here, rather than in 533 `finish()` calls and 44 inline finish
dicts. A test ABOUT the rung scripts its silent finish as a `Completion`, which the endpoint
returns verbatim.
"""

from __future__ import annotations

from rsched.engine.recipeproposal import MARKER

#: What a scripted run writes as its verdict: an ANSWER that proposes nothing, so no card is
#: filed and no Decisions row appears for a test fixture.
NULL_VERDICT = f"{MARKER} none — scripted run, no recipe judged."


def with_verdict(action: dict) -> dict:
    """`action` with the verdict appended to a FINISH summary that lacks one.

    Every other kind passes through untouched, as does a finish whose summary already carries
    the marker — a test that writes its own verdict keeps it verbatim.
    """
    if action.get("kind") != "finish":
        return action
    summary = str(action.get("summary") or "")
    if MARKER in summary:
        return action
    return {**action, "summary": f"{summary}\n{NULL_VERDICT}" if summary else NULL_VERDICT}


def verdicted(reply):
    """One scripted reply, with any finish DICT in it carrying its verdict.

    Reaches the two shapes the endpoint reads as a dict: the bare action, and the
    `(system marker, action)` pair. A callable, an Exception or a `Completion` is the test
    scripting the raw wire and passes through.
    """
    if isinstance(reply, dict):
        return with_verdict(reply)
    if isinstance(reply, tuple) and len(reply) == 2 and isinstance(reply[1], dict):
        return (reply[0], with_verdict(reply[1]))
    return reply


def finish(status: str = "ok", summary: str = "done") -> dict:
    """A scripted finish action, carrying the verdict its run owes."""
    return with_verdict({"say": "Wrapping up.", "kind": "finish",
                         "status": status, "summary": summary})
