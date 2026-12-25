"""A finishing run's own RECIPE REVISIONS — asked by the engine, answered in the summary, filed
as one proposal.

- **The ask** sits in the FINISH block of the state digest (`engine/prompt/finish_digest.py`),
  said once per run — not in the harness, whose engine contract is held to a shrink-only budget.
- **The answer** rides the finish summary: one line per revision beginning `RECIPE REVISION:`,
  or `RECIPE REVISION: none — <why>`. It is owed every run, because silence leaves a recipe
  nobody judged indistinguishable from one judged fine; the finish gate reads it here.
- **The proposal** is filed by the close-out, as ONE card on the operator's Decisions page: a
  scheduled run holds no `write_recipe`, and approving the card arms the revise flow
  (`runs/revise.py`). A run that already holds recipe self-write files no card.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from typing import TYPE_CHECKING

from rsched.messages import pending
from rsched.runs import runkind

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext

log = logging.getLogger("rsched.recipeproposal")

KIND = "recipe-revision"

#: The line prefix the ask asks for, and the one thing `extract` keys on. Upper case and
#: followed by a colon so it cannot collide with prose a summary would write anyway.
MARKER = "RECIPE REVISION:"

#: What the event's `revisions` says when the run ANSWERED the ask and named no revision. A
#: token, not a sentence: a reader counting answered asks matches it, and the three states a
#: finishing run can leave are then `<a card id>` / `NONE` / no event at all.
NONE = "none"

#: How many revision lines one proposal carries. A run with more to say than this is writing a
#: redesign, not a revision, and the card has to stay readable at a glance.
MAX_LINES = 8

#: A revision VERDICT that says there is NO revision, after punctuation and emphasis are
#: stripped. Deliberately a closed set of wordings, not a pattern: guessing at "looks empty"
#: would drop changes the operator needs to see.
_NULL = frozenset({
    "none", "no change", "no changes", "nothing", "not needed", "n/a", "na",
    "none needed", "no revision", "no revisions", "no revision needed",
    "no revisions needed", "none this run", "no change needed", "no changes needed",
    "nothing to change", "nothing to add", "unchanged", "recipe unchanged",
    "no recipe change", "no recipe changes",
})


#: What ends a revision line's VERDICT clause. The null set is matched against what stands
#: BEFORE the first of these, never the whole line: a complying run writes its verdict AND its
#: reason (`none — the recipe served this run as written; …`), while a real revision's opening
#: clause names the FILE it would change. A full stop ends the clause only where it ends a
#: sentence, not inside a file name like `main.md`.
_CLAUSE_END = re.compile(r"—|–|;|:|,| - |\.(?!\w)")
#: A null verdict may name WHERE nothing changes (`none needed in main.md/stages/`) and stays
#: null only while that scope is nothing but files and recipe words.
_SCOPED = re.compile(r"\s+(?:in|to|for)\s+")
_SCOPE_WORDS = frozenset({"the", "my", "its", "this", "any", "recipe", "main", "stages",
                          "stage", "modules", "module", "file", "files", "and", "or"})
_SCOPE_FILE = re.compile(r"[\w.-]+\.(?:md|ya?ml)")


def _verdict(text: str) -> str:
    """A revision line's opening clause, normalised the way `_NULL` is written."""
    found = _CLAUSE_END.search(text)
    return text[:found.start() if found else len(text)].strip(" \t.!*_`-—–").casefold()


def _is_null(verdict: str) -> bool:
    """Does this opening clause say there is NO revision — bare, or scoped to the recipe?"""
    return verdict in _NULL or any(
        verdict[:at.start()] in _NULL and all(
            word in _SCOPE_WORDS or _SCOPE_FILE.fullmatch(word)
            for word in re.split(r"[\s/,&+`]+", verdict[at.end():]) if word)
        for at in _SCOPED.finditer(verdict))


def asks_for_revisions(ctx: RunContext) -> bool:
    """Whether THIS run is asked for its own recipe revisions at all — the ONE predicate the
    ask, the gate's rung and the card read, so they can never disagree about who has a recipe.

    A run is asked only when it HAS a recipe of its own to revise. Three kinds do not:

    * a CHILD run (`ctx.depth > 0`) — its task is its parent's brief;
    * a CONVERSATION — its "recipe" is the shared `converse` pattern, not its own document;
    * a DETACHED BACKGROUND TASK — a one-shot brief with no recipe to edit.
    """
    return (ctx.depth == 0 and not runkind.is_conversation(ctx)
            and not runkind.is_detached_run(ctx))


def digest_ask(*, unlocked: bool) -> str:
    """The engine's ask, for the digest's FINISH block — every finishing routine run reads it.

    Two wordings, by what the run may actually DO: told to propose a change it may make, it
    routes around its capability; told to edit a recipe the engine refuses, it obeys a falsehood.
    """
    owed = (f"The verdict is owed EVERY run, even when nothing changes: write `{MARKER} none "
            "— <why it held>` for a recipe that served this run as written, which proposes "
            "nothing. Silence is the one answer the record cannot read: it leaves a recipe "
            "nobody judged indistinguishable from one judged fine, run after run.")
    if unlocked:
        return ("RECIPE REVISIONS: before you finish, say whether your own recipe should "
                "change — it IS writable to you this run, so make the edit and say in the "
                f"summary what you changed and what this run showed, one line per change "
                f"beginning `{MARKER}`. {owed}")
    return ("RECIPE REVISIONS: before you finish, say whether your own recipe should change — "
            f"one line in the summary per revision, beginning `{MARKER}` and naming the file, "
            "the change, and what THIS run showed — the change a general rule with its reason, "
            "not this run's incident and no dates. You hold no recipe-writing capability, so "
            "those lines are filed as one proposal on the operator's Decisions page; approving "
            "it resumes this run with your recipe writable, so the change is made where it was "
            f"reasoned. {owed}")


def answered_the_ask(summary: str) -> bool:
    """Did this summary ANSWER the recipe-revision ask at all — a real revision, or a verdict
    that there is none? The predicate the finish gate's rung reads: a summary carrying neither
    never addressed the ask, which is the one state the record cannot interpret.
    """
    return any(True for _ in _marked(summary))


def deferral_message() -> str:
    """What a finish missing its recipe verdict is handed back — the rung's own teaching."""
    return ("OBSERVATION (finish deferred): your summary says nothing about your own recipe, "
            f"so add the verdict and finish again. One line beginning `{MARKER}`: name the "
            "file and the change where this run showed the recipe wrong, or write "
            f"`{MARKER} none — <why it held>` where it served as written. Either answers the "
            "ask; only the first proposes anything. The verdict is owed every run, because a "
            "recipe nobody judged and a recipe judged fine look identical in the record.")


def _marked(summary: str) -> Iterator[tuple[str, bool]]:
    """`(text, is a null verdict)` for each line of `summary` that answers the ask.

    Tolerant on the left of the marker (a run writes `- RECIPE REVISION: …` inside a list as
    readily as a bare line) and strict about the marker itself, so prose about a revision is
    never read as one; a bare marker with nothing after it answers nothing.
    """
    for raw in (summary or "").splitlines():
        head, sep, rest = raw.partition(MARKER)
        if not sep or head.strip(" \t-*>#"):
            continue
        if text := rest.strip():
            yield text, _is_null(_verdict(text))


def extract(summary: str) -> list[str]:
    """The revision lines a summary carries — what follows `MARKER` on each, trimmed and
    capped at `MAX_LINES`.

    A null verdict files nothing: a run may SAY its recipe needed no change
    (`RECIPE REVISION: none.`), and that must not become a card. Only a verdict that says
    *there is no revision* is dropped: "none of the stages name the cursor" survives.
    """
    return [text for text, null in _marked(summary) if not null][:MAX_LINES]


def null_verdict(summary: str) -> bool:
    """Did this summary ANSWER the ask with a verdict that says there is NO revision?

    `extract` returns nothing both for a run that SAID its recipe needed no change and for one
    that never addressed the ask; this tells the two apart.
    """
    return any(null for _text, null in _marked(summary))


def maybe_propose(ctx: RunContext, summary: str) -> str:
    """File the one card for the revisions this run's summary named; its proposal id, or "".

    Called from the close-out every ending shares (`closeout.finish_run`), not from the finish
    gate: a run that spends its reserved finish turn never reaches the gate. Best-effort — a
    store write never fails a finished run — and a run that may write its own recipe files
    nothing.
    """
    if not asks_for_revisions(ctx):
        return ""
    if ctx.grants is not None and ctx.grants.recipe_unlocked:
        return ""
    lines = extract(summary)
    if not lines:
        # A null VERDICT is an answer and is recorded as one — no card, no Decisions row, one
        # event — so the record can tell an answered ask from an unaddressed one.
        if null_verdict(summary):
            ctx.transcript.event("stopping_update", {"recipe_proposal": "",
                                                     "revisions": NONE,
                                                     "run_id": ctx.run_id})
        return ""
    slug = ctx.routine.slug
    first = lines[0] if len(lines) == 1 else f"{lines[0]} (+{len(lines) - 1} more)"
    try:
        rec = pending.queue(
            ctx.server, kind=KIND, routine=slug, run_id=ctx.run_id,
            fields={"lines": lines, "run_id": ctx.run_id},
            summary=f"{ctx.routine.name or slug} proposes a revision to its own recipe — "
                    f"{first}")
    except OSError as exc:
        log.warning("recipe-revision: could not queue %s's proposal: %s", slug, exc)
        return ""
    # `stopping_update` is the existing event for what a run leaves standing: no new event type
    ctx.transcript.event("stopping_update", {"recipe_proposal": rec["id"],
                                             "lines": lines, "run_id": ctx.run_id})
    log.info("recipe-revision: %s proposed %d revision(s) to its recipe, card %s",
             slug, len(lines), rec["id"])
    return str(rec["id"])
