"""A `config_patch` the routine's own `config_confirm` dial permits is QUEUED, not filed as a card.

The verdict is `configdial`'s; this module decides only whether the ask is one the dial may speak
for. It is not when the patch is another routine's, the instance's or a model catalog row's, when
the ask also needs an ANSWER, or when a child run asks. A taken patch comes back as a normal
`ask_user` result saying it is queued; the drainer records the outcome, and a refusal at the write
files the ordinary card under the same qid.
"""

from __future__ import annotations

from rsched.permissions import configdial
from rsched.settings import autoapply
from rsched.settings.configflow import MODEL_ROW_KEY, SERVER_KEY


def _refusals(ctx, patch: dict, *, needs_answer: bool, config_target: str) -> list[str]:
    """Why this patch may NOT apply autonomously, for the run to read — empty when it may."""
    if SERVER_KEY in patch:
        return [(f"a {SERVER_KEY!r} patch is the INSTANCE's config: `config_confirm` is a "
                 f"per-routine dial, so an instance change stays the operator's decision.")]
    if MODEL_ROW_KEY in patch:
        return [(f"a {MODEL_ROW_KEY!r} patch changes a row of the INSTANCE's model catalog, "
                 f"which every routine draws from: `config_confirm` is a per-routine dial and "
                 f"does not speak for the fleet, so it stays the operator's decision.")]
    if ctx.depth > 0:
        return [("a child run's ask is the routine's decision, not the child's: a sub-run "
                 "holds no capabilities of its own.")]
    if needs_answer:
        return [("this ask needs an ANSWER as well as a patch (it is blocking, offers options "
                 "or carries an access request), so its record stays a decision.")]
    return configdial.refusals(patch, configdial.level_of(ctx.routine.capabilities),
                               cross_routine=bool(config_target))


def take(ctx, patch: dict | None, *, qid: str, question: str, needs_answer: bool,
         config_target: str) -> tuple[dict, str]:
    """`(observation fields, "")` when the patch was queued for autonomous apply, `({}, why)`
    when the dial does not permit it, and `({}, "")` when there is nothing to say: no patch, or
    a full spool, whose ask simply keeps its card.
    """
    if not patch:
        return {}, ""
    if why := _refusals(ctx, patch, needs_answer=needs_answer, config_target=config_target):
        return {}, why[0]
    level = configdial.level_of(ctx.routine.capabilities)
    if autoapply.queue(ctx.server.routines_home, ctx.routine.slug, patch=patch, level=level,
                       qid=qid, run_id=ctx.run_id, question=question) is None:
        return {}, ""
    return {"config_applied": "queued", "config_fields": sorted(patch),
            "config_confirm": level}, ""
