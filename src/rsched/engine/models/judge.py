"""Whether a reply's action may run: parsing it, repairing it, and every check it must pass.

A chained action is judged by the same function as a reply's first one, or the chain would be a
hole in the permission model.
"""

from __future__ import annotations

from rsched.core.schema_guard import validate
from rsched.engine.actions import denialmemo, kindaliases, paramsalvage, writeform
from rsched.engine.actions.actions import normalize_action, validate_action
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.authoring import recreate_denial
from rsched.engine.actions.renamedkinds import hint as renamed_kind_hint
from rsched.engine.actions.replyactions import reply_actions
from rsched.engine.actions.shiftedfields import (
    field_shift_diagnosis,
    unkind_diagnosis,
    util_rejection_outcome,
)
from rsched.permissions.availability import request_denial
from rsched.permissions.grantpolicy import REQUEST_ROUTE_MARK


def action_candidate(loop, completion) -> tuple[dict, list]:
    """`(candidate, problems)` for the first action the reply wrote. Raises `SchemaViolation` when
    the reply holds no JSON object.

    Every later action is queued on `loop.chain_queue`, to run in this turn or be named back
    unexecuted (engine/actions/chain.py). Each attempt overwrites the queue, so the accepted
    reply's list is what the turn reads.
    """
    first, *loop.chain_queue = reply_actions(completion)
    return judge(loop, first)


def judge(loop, action: dict) -> tuple[dict, list]:
    """One action repaired and normalized, with the problems that forbid it: the schema's, then
    the kind's, capability's and grant's, then a repeat of an authoring or access request that
    was already denied.
    """
    # A parameter the transport glued onto its neighbour is put back BEFORE validation.
    repaired, salvaged = paramsalvage.repair(action)
    if salvaged:
        paramsalvage.record(loop.ctx, action, salvaged)
    candidate = normalize_action(repaired)
    if (spelled := kindaliases.spelled_kind(repaired)) is not None:
        candidate = kindaliases.Spelled(candidate, spelled)   # the mark `loop._land` records
    # Whether this write creates its target is read here once: the hold rendered for it and the
    # one its execution clears must agree.
    candidate = writeform.stamp(candidate, loop.ctx)
    problems = (validate(candidate, ACTION_SCHEMA)
                or validate_action(candidate, allowed_kinds=loop.allowed_tools,
                                   grants=loop.grants)
                or recreate_denial(loop, candidate)
                or request_denial(loop, candidate))
    problems = denialmemo.answer(loop, candidate, problems)
    if problems and any(REQUEST_ROUTE_MARK in str(p) for p in problems):
        loop.ctx.last_denial_turn = loop.ctx.turn + 1   # the turn this refusal is costing
    if problems and isinstance(candidate, dict):
        # A refused util call never reaches the executor, so this is the one place to count it.
        counted = util_rejection_outcome(candidate, allowed_kinds=loop.allowed_tools,
                                         grants=loop.grants)
        if counted is not None:
            loop.ctx.count_util(*counted)
    return candidate, problems


def diagnose(action: dict, loop=None) -> str:
    """What can be said about an invalid action beyond the schema's own lines, in reading order: a
    retired kind, a kind that is really a field or a util, a field shift. With `loop` the util
    reading asks the live catalog instead of guessing.
    """
    return "\n\n".join(part for part in (renamed_kind_hint(action), unkind_diagnosis(action, loop),
                                         field_shift_diagnosis(action)) if part)
