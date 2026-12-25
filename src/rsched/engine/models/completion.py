"""One valid action from the model — the completion side of a turn: the schema-guarded
retry cycle (≤3 attempts), model failover down the role's fallback chain (hard failures,
empty-reply streaks, AND classifier refusals — the last never retried same-model),
repeat-streak schema shedding, refusal referral to the `uncensored` model,
image→vision-util fallback, the prompt-size compaction gate, and usage folding. Every
function takes the live EngineLoop; the turn ORDER stays in loop.run().

A turn REJECTED here also files a `wrong_turn_detected` health event (`engine/loop/wrongturn.py`).
It is a MEASUREMENT only: it changes no effort, model or attempt budget.
"""

from __future__ import annotations

import json
import time

from rsched.core.schema_guard import SchemaViolation, extract_json, retry_message, validate
from rsched.endpoints.base import EndpointError
from rsched.endpoints.transport import retry_base_delay
from rsched.endpoints.usage import fold_usage as base_fold
from rsched.engine.actions import denialmemo, kindaliases, paramsalvage, schemamemo, writeform
from rsched.engine.actions.actions import normalize_action, validate_action
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.renamedkinds import hint as renamed_kind_hint
from rsched.engine.actions.replyactions import reply_actions
from rsched.engine.actions.schema.kindexamples import KIND_EXAMPLES
from rsched.engine.actions.shiftedfields import (
    field_shift_diagnosis,
    unkind_diagnosis,
    util_rejection_outcome,
)
from rsched.engine.loop import turndebris, wrongturn
from rsched.engine.prompt.schemaindex import attempt_was_enforced as enforced
from rsched.engine.prompt.window import _override_window, compact_if_needed, note_prompt_size

from . import overflow, turntakeover
from .completionrequest import complete_attempt
from .degrade import (
    _handle_empty,
    _handle_refusal,
    _intercept_refusal_finish,
    _recover_transport,
)

MAX_SCHEMA_ATTEMPTS = 3   # 1 initial + 2 retries per turn

# Refusal-shaped stop reasons: anthropic's "refusal", openai-compatible "content_filter" (or a
# promoted `message.refusal`). Checked BEFORE the empty branch, and never retried same-model —
# see _handle_refusal.
REFUSAL_STOPS = frozenset({"refusal", "content_filter"})


def diagnose(obj: dict, loop=None) -> str:
    """Everything we can say about an INVALID action beyond the schema's lines, in reading
    order: a retired kind, a kind that is really a field or a util, then a field shift
    (`shiftedfields.unkind_diagnosis` records why these three cannot overlap, and what `loop`
    buys the util branch: the live catalog instead of a heuristic).
    """
    return "\n\n".join(part for part in (renamed_kind_hint(obj), unkind_diagnosis(obj, loop),
                                         field_shift_diagnosis(obj)) if part)


def fold_usage(usage_sum: dict, completion) -> None:
    """Fold one completion's usage into this turn's running sum: in/out, cache traffic (kept
    out of `in`), cost, and the serving provider (aggregators route per request). The serving
    MODEL is stamped by the caller once an action is accepted.
    """
    base_fold(usage_sum, completion.usage)
    if completion.provider:
        usage_sum["provider"] = completion.provider


def _is_prose_reply(text: str) -> bool:
    """Whether the reply carries no JSON object at all.

    A refusal is PROSE; an action that merely failed VALIDATION is malformed and must not cost
    a refusal-classifier round-trip.
    """
    try:
        extract_json(text or "")
    except SchemaViolation:
        return True
    return False


def _adopt_model(loop, pair) -> tuple:
    """Take up a (endpoint, ref) the failover/refusal path switched to: re-apply this run's
    window correction, stamp it on the run, and RE-FIT the prompt to ITS window.

    The re-fit is load-bearing: the prompt was compacted under the FAILED model's window, and a
    smaller fallback must not be handed it oversize.
    """
    endpoint, ref = pair
    ref = _override_window(loop, ref)
    loop.ctx.main_model = f"{ref.endpoint}/{ref.model}"
    compact_if_needed(loop, endpoint, ref)
    return endpoint, ref


def _adopt_recovered(loop, pair, refstate: dict) -> tuple[tuple, bool]:
    """Take up the pair `_recover_transport` returned, and say whether it is a TAKEOVER: a
    forwarded-400 refusal flags `transport_takeover`, and its pair goes through
    `turntakeover.adopt_takeover` (media converted first, D315); any other is a plain fallback.
    """
    handed_over = bool(refstate.pop("transport_takeover", False))
    adopt = turntakeover.adopt_takeover if handed_over else _adopt_model
    return adopt(loop, pair), handed_over


def _turn_schema(loop) -> dict | None:
    """The schema THIS turn posts — the loop's action schema, or none at all.

    Shed by `_schema_off` (off for the rest of the run) or `_shed_schema_turns` (the next
    reply only). The per-turn counter is spent HERE whichever of the two sheds.
    """
    shed = loop._shed_schema_turns > 0
    if shed:
        loop._shed_schema_turns -= 1
    return None if (loop._schema_off or shed) else loop.action_schema


def _record_rejection(loop, exc, completion, *, attempt: int, repeated: bool,
                      raw: str, action: dict | None = None,
                      wire_schema: bool | None = None) -> str:
    """File this rejection everywhere it is recorded, and return what the run already knew.

    Three records: the transcript `error` event, the per-run counter, and the
    `wrong_turn_detected` health event. Returns `schemamemo.recall`'s sentence naming the turn
    this rejection was FIRST earned at ("" the first time) — consulted before the records are
    written, so the transcript can say so.

    `action` is the rejected action as it parsed, or None when the reply was not an object.
    Only the health row is DURABLE — the transcript goes with the run directory at retention —
    so it carries the action's own bounded rendering (`wrongturn.specimen`), and `wire_schema`
    (`schemaindex.attempt_was_enforced`) for the same reason: a rejection under a
    provider-enforced grammar is a different event from one without.
    """
    ctx = loop.ctx
    recalled = schemamemo.recall(loop, exc.problems, turn=ctx.turn + 1)
    ctx.transcript.event("error", {"where": "schema", "attempt": attempt,
                                   "message": str(exc)[:500], "raw": raw[:1500],
                                   **({"recalled": True} if recalled else {}),
                                   **({"provider": completion.provider}
                                      if completion.provider else {})})
    ctx.note_schema_retry()
    wrongturn.record(ctx, "repeat_invalid" if (repeated or recalled) else "schema_rejected",
                     turn=ctx.turn + 1, detail=str(exc)[:200], action=action,
                     wire_schema=wire_schema)
    return recalled


def _correct(loop, exc, completion, *, raw: str, repeated: bool, recalled: str,
             kind_hint: str | None, attempt: int, schema: dict | None) -> dict | None:
    """Queue the correction this rejected attempt earns, and return the schema the NEXT attempt
    posts — the same one, or None to drop the provider grammar.

    D146-C: when the object itself is field-shifted, say so instead of letting the correction
    describe whichever field happened to carry a constraint. The grammar is dropped in two
    cases: a rejection the run has ALREADY earned (F736 — a constrained decoder is the likeliest
    author of a verbatim repeat), and the last attempt, where persistent violations under a
    provider-enforced grammar are usually the grammar's own (empty-string debris fields are its
    signature). The contract still demands one object either way.
    """
    turndebris.append(
        loop, {"role": "assistant", "content": raw[:4000]},
        {"role": "user", "content": retry_message(
            exc.problems, example=KIND_EXAMPLES.get(kind_hint or ""),
            repeated=repeated,
            diagnosis=diagnose(completion.parsed or {}, loop),
            help_text=schemamemo.field_help(exc.problems),
            recalled=recalled)})
    return None if (recalled or attempt == MAX_SCHEMA_ATTEMPTS - 1) else schema


def next_action(loop) -> tuple[dict | None, dict]:
    ctx = loop.ctx
    # While an uncensored TAKEOVER window is open (engine/models/refusal.py) that model serves THIS
    # turn; the regular chain serves again once it closes.
    chain, endpoint, ref, on_takeover = turntakeover.serve_turn_head(loop)
    usage_sum: dict = {"in": 0, "out": 0}   # + "model"/"role"/"provider" attribution on success
    schema = _turn_schema(loop)
    prev_raw: str | None = None
    # Shared across attempts: one refusal-clarification pass per turn, the consecutive-empty
    # streak, and (D188) the ROLE serving this turn — moved to "uncensored" only by the seam
    # that actually hands the turn over, never from `on_takeover` alone.
    refstate = {"takeover_tried": False, "empty": 0,
                "role": "uncensored" if on_takeover else "main"}
    overflow.new_turn(loop)         # the oversize-shrink allowance is per TURN, like these
    turndebris.new_turn(loop)       # what elicits only this turn's action, dropped on success
    attempt = 0
    while attempt < MAX_SCHEMA_ATTEMPTS:
        attempt += 1
        try:
            completion = complete_attempt(loop, endpoint, ref, schema, attempt=attempt)
        except EndpointError as exc:
            # media repair / transport failover — neither consumes a schema attempt;
            # a chain-exhausted failure re-raises out of _recover_transport. A refusal
            # forwarded as a 400 arms the uncensored takeover (degrade) before the
            # chain: the pair is ADOPTED as a takeover (media converted first, D315),
            # not a plain fallback, and its output IS this turn's action.
            (endpoint, ref), handed_over = _adopt_recovered(
                loop, _recover_transport(loop, chain, endpoint, ref, exc, refstate), refstate)
            on_takeover = turntakeover.note_takeover(refstate, on_takeover, handed_over)
            attempt -= 1
            continue
        fold_usage(usage_sum, completion)
        # The provider's count of the prompt just posted calibrates our estimate; loop.messages
        # is still exactly what was sent.
        note_prompt_size(loop, ref, completion.usage)
        # `handed_over`: the switch is an uncensored TAKEOVER, not a plain fallback.
        switched, handed_over = None, False
        if completion.stop_reason in REFUSAL_STOPS:
            # A refused turn is never a usable action nor a same-model retry, even with partial
            # text: clarify, then advance the chain (raises when it is exhausted).
            switched, handed_over = _handle_refusal(
                loop, completion, chain, ref, attempt, refstate)
            on_takeover = turntakeover.note_takeover(refstate, on_takeover, handed_over)
        elif completion.is_empty():
            switched = _handle_empty(loop, completion, chain, ref, attempt, refstate)
            if switched is None:
                if attempt == MAX_SCHEMA_ATTEMPTS - 1:
                    schema = None
                # Same knob as endpoints.transport.with_retries (zeroed in the suite).
                time.sleep(1.5 * attempt * retry_base_delay())
                continue
        if switched is not None:
            # A TAKEOVER goes through turntakeover (its media is converted to text first,
            # D315); a plain fallback keeps its media — `failover.fits` already weighed
            # multimodality when it picked that chain member.
            endpoint, ref = (turntakeover.adopt_takeover(loop, switched) if handed_over
                             else _adopt_model(loop, switched))
            attempt -= 1   # the fallback model gets this attempt's clean retry
            continue
        refstate["empty"] = 0
        kind_hint: str | None = None
        # The parsed action, kept for the REJECTION RECORD: `action_candidate` raises on a reply
        # that is not an object at all, so this stays None and the row carries no specimen.
        rejected: dict | None = None
        try:
            candidate, problems = action_candidate(loop, completion)
            rejected = candidate if isinstance(candidate, dict) else None
            if rejected is not None and rejected.get("kind") in KIND_EXAMPLES:
                kind_hint = rejected["kind"]
            if problems:
                raise SchemaViolation(problems)
            # A refusal can also arrive SCHEMA-VALID — a finish(status=failed) whose summary
            # is the decline prose. Intercept it, clarify, and re-drive.
            if not refstate["takeover_tried"]:
                intercepted, target = _intercept_refusal_finish(
                    loop, candidate, ref, refstate)
                if intercepted:
                    if target is not None:
                        endpoint, ref = turntakeover.adopt_takeover(loop, target)
                    on_takeover = turntakeover.note_takeover(
                        refstate, True, target is not None)
                    attempt -= 1   # the re-driven turn is not a schema violation
                    continue
            turndebris.drop(loop)
            usage_sum["model"] = f"{ref.endpoint}/{ref.model}"   # per-turn attribution
            usage_sum["role"] = refstate["role"]   # …and the ROLE that resolved to it (D188)
            if not on_takeover:
                # A clean regular-chain turn RESETS the refusal back-off episode.
                ctx.refusal_level = 0
            return candidate, usage_sum
        except SchemaViolation as exc:
            raw = completion.text or json.dumps(completion.parsed or {})
            repeated = prev_raw is not None and raw.strip() == prev_raw.strip()
            prev_raw = raw
            recalled = _record_rejection(
                loop, exc, completion, attempt=attempt, repeated=repeated, raw=raw,
                action=rejected, wire_schema=enforced(schema, endpoint))
            # A free-text reply judged a content REFUSAL hands the whole turn to the routine's
            # uncensored model (engine/models/refusal.py); its output IS this turn's action.
            if not refstate["takeover_tried"]:
                adopted = turntakeover.engage_turn_takeover(loop, ref, completion, refstate)
                if adopted is not None:
                    refstate["takeover_tried"] = True
                    endpoint, ref = adopted
                    on_takeover = True   # takeover-served, never resets episode
                    attempt -= 1
                    continue
            schema = _correct(loop, exc, completion, raw=raw, repeated=repeated,
                              recalled=recalled, kind_hint=kind_hint, attempt=attempt,
                              schema=schema)
    ctx.note_schema_forcefail()
    # Every attempt spent, no action accepted: filed for the rate only; the run ends on
    # `verdicts.no_action_verdict`.
    wrongturn.record(ctx, "attempts_exhausted", turn=ctx.turn + 1,
                     detail=f"no action accepted in {MAX_SCHEMA_ATTEMPTS} schema attempts",
                     wire_schema=enforced(schema, endpoint))
    return None, usage_sum


def action_candidate(loop, completion) -> tuple[dict, list]:
    """Parse a completion into a normalized action candidate plus validation problems
    (schema first, then per-kind/permission checks). Raises on unparseable text —
    callers decide whether that is a retry or a silent fallback.

    The candidate is the FIRST action the reply wrote; every later one is queued on
    `loop.chain_queue`, to run in order inside this same turn (engine/actions/chain.py) or —
    chaining off, a finish, the reserved turn — to be named back unexecuted. Set on every attempt,
    so the accepted one's list is what the turn's observation reads.
    """
    first, *loop.chain_queue = reply_actions(completion)
    return judge(loop, first)


def judge(loop, action: dict) -> tuple[dict, list]:
    """Repair, normalize and CHECK one action the model wrote: `(candidate, problems)`.

    The four checks every action meets — the schema, the per-kind/capability/grant validator, a
    denied authoring recreate, a denied access request — after parameter salvage. A chained
    action (engine/actions/chain.py) is checked by this same function, or the chain would be a hole
    in the permission model.
    """
    from rsched.engine.actions.authoring import (
        recreate_denial,  # function-level: authoring pulls in the ask stack
    )
    from rsched.permissions.availability import request_denial
    from rsched.permissions.grantpolicy import REQUEST_ROUTE_MARK

    # A parameter the transport glued onto its neighbour is put back BEFORE validation.
    repaired, salvaged = paramsalvage.repair(action)
    if salvaged:
        paramsalvage.record(loop.ctx, action, salvaged)
    candidate = normalize_action(repaired)
    if (spelled := kindaliases.spelled_kind(repaired)) is not None:
        candidate = kindaliases.Spelled(candidate, spelled)   # the mark `loop._land` records
    # D342: whether this write CREATES its target is read HERE, once — `canon` may not touch the
    # disk, and the hold it renders for must match the one `hold.rearm` clears (engine/writeform)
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
        # per-util telemetry: a denied/malformed util call never reaches the executor —
        # this validation seam is the only place it can be counted (util_stats)
        counted = util_rejection_outcome(candidate, allowed_kinds=loop.allowed_tools,
                                         grants=loop.grants)
        if counted is not None:
            loop.ctx.count_util(*counted)
    return candidate, problems


