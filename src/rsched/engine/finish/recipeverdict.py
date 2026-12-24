"""The finish gate's side of D200: is this run's recipe VERDICT owed, and was it given?

Apart from `engine/finish/recipeproposal.py` on purpose, and the split is the architecture rather
than tidiness. FILING the proposal belongs to the close-out every ending shares
(`loopend.finish_run`), because a run that spends its reserved finish turn never reaches the gate —
and that ending is the one most likely to have learned something about its own recipe
(`tests/test_recipe_revision.py` pins the gate's source free of the filing module). READING the
summary for a verdict belongs to the gate, which is the only seam that can hand a turn back.

Why the verdict is owed at all, and every run: the ask is in every routine run's FINISH block,
and SILENCE is the one answer the record cannot interpret — a recipe nobody judged and a recipe
judged fine are byte-identical without it. The operator has asked for it twice, the second time
as a standing order that the verdict be folded into every report; the week before this module,
a third of the fleet's runs still said nothing either way.
"""

from __future__ import annotations

from . import recipeproposal


def owed(ctx) -> bool:
    """Is a verdict owed by THIS run — the same predicate the ask itself reads.

    So the gate can never demand one from a run that was never asked: a conversation has no
    recipe of its own, a child's task is its parent's brief, a detached brief has none to edit
    — the operator's own words: "never suggest recipe improvements for anything else but
    routine runs".
    """
    return recipeproposal.asks_for_revisions(ctx)


def answered(summary: str) -> bool:
    """Did this summary answer the ask — a real revision, or a verdict that there is none?"""
    return recipeproposal.answered_the_ask(summary)


def deferral() -> str:
    """What a finish missing its verdict is handed back."""
    return recipeproposal.deferral_message()
