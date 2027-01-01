"""One valid action from the model: the completion side of a turn.

`next_action` asks, checks the reply, and corrects or recovers until an action passes or the
schema attempts are spent. Only a reply that was wrong or empty costs an attempt; a recovery
(`degrade.py`) puts another model, or a repaired prompt, in place of the same one. What a turn
does before and after this is `EngineLoop.run`'s.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

from rsched.core.schema_guard import SchemaViolation, retry_message
from rsched.endpoints.base import EndpointError
from rsched.endpoints.transport import retry_base_delay
from rsched.endpoints.usage import fold_usage
from rsched.engine.actions import diagnosis, rejectionmemo
from rsched.engine.actions.schema.kindexamples import KIND_EXAMPLES
from rsched.engine.loop import turndebris, wrongturn
from rsched.engine.prompt import schemaindex
from rsched.engine.prompt.window import note_prompt_size

from . import degrade
from .judge import action_candidate, diagnose
from .refusal import REFUSAL_STOPS
from .serving import Serving, serve_turn_head

MAX_SCHEMA_ATTEMPTS = 3   # 1 initial + 2 retries per turn


def _turn_schema(loop) -> dict | None:
    """The schema this turn posts, or None when the grammar was shed for the rest of the run
    (`_schema_off`) or for the next reply alone, whose counter is spent here.
    """
    shed = loop._shed_schema_turns > 0
    if shed:
        loop._shed_schema_turns -= 1
    return None if (loop._schema_off or shed) else loop.action_schema


def _request(loop, serving: Serving, schema: dict | None, *, attempt: int) -> Any:
    """Post the prompt as it stands to the serving model. The contract is checked here, beside the
    call, because the retry loop may have shed the schema or switched the endpoint since the turn
    began.
    """
    ref = serving.ref
    schemaindex.request_contract(loop, serving.endpoint, schema, window=ref.context_tokens)
    return serving.endpoint.complete(
        loop.messages, model=ref.model, schema=schema, effort=ref.effort,
        temperature=ref.temperature, max_tokens=ref.max_tokens,
        # what the usage record calls this request; the transport never sees it
        purpose=f"turn {loop.ctx.turn + 1}" + ("" if attempt == 1 else f" · retry {attempt}"),
        kind="turn")


@dataclass(frozen=True)
class _Rejection:
    """A reply that yielded no valid action, and what its records and its correction need."""

    problems: list[str]
    completion: Any
    #: The action as it parsed; None when the reply held no JSON object.
    action: dict | None
    attempt: int
    raw: str
    #: The model wrote exactly this on the attempt before.
    repeated: bool
    #: Whether the provider enforced a grammar on it: a different event from one without.
    wire_schema: bool


def _record_rejection(loop, rejection: _Rejection) -> str:
    """File the rejection in the transcript, the run's counter and the health stream, and return
    the sentence naming the turn that first earned it, "" the first time.
    """
    ctx, provider = loop.ctx, rejection.completion.provider
    # the memo's own key and turn, which a resumed leg rebuilds the memo from
    message = rejectionmemo.rejection_key(rejection.problems)
    recalled = rejectionmemo.recall(loop, rejection.problems, turn=ctx.turn + 1)
    ctx.transcript.event("error", {"where": "schema", "attempt": rejection.attempt,
                                   "turn": ctx.turn + 1,
                                   "message": message, "raw": rejection.raw[:1500],
                                   **({"recalled": True} if recalled else {}),
                                   **({"provider": provider} if provider else {})})
    ctx.note_schema_retry()
    wrongturn.record(ctx, "repeat_invalid" if (rejection.repeated or recalled)
                     else "schema_rejected",
                     turn=ctx.turn + 1, detail=message[:200], action=rejection.action,
                     wire_schema=rejection.wire_schema)
    return recalled


def _correct(loop, rejection: _Rejection, recalled: str, schema: dict | None) -> dict | None:
    """Queue the correction the model reads next, and return the schema the next attempt posts.

    The grammar is dropped when the run has earned this rejection before, since a constrained
    decoder is the likeliest author of a verbatim repeat, and on the last attempt, where a
    persistent violation is usually the grammar's own doing. The contract still asks for one
    object either way.
    """
    kind = (rejection.action or {}).get("kind")
    turndebris.append(
        loop, {"role": "assistant", "content": rejection.raw[:4000]},
        {"role": "user", "content": retry_message(
            rejection.problems,
            example=KIND_EXAMPLES.get(kind) if isinstance(kind, str) else None,
            repeated=rejection.repeated,
            diagnosis=diagnose(rejection.completion.parsed or {}, loop),
            help_text=diagnosis.field_help(rejection.problems),
            recalled=recalled)})
    return None if (recalled or rejection.attempt == MAX_SCHEMA_ATTEMPTS - 1) else schema


def _checked(loop, completion) -> tuple[dict | None, list[str]]:
    """The reply's first action and what is wrong with it. The action is None when the reply held
    no JSON object; an action without problems may run.
    """
    try:
        return action_candidate(loop, completion)
    except SchemaViolation as exc:
        return None, exc.problems


def next_action(loop) -> tuple[dict | None, dict]:
    """`(action, usage)` for the turn about to be taken. The action is None once every schema
    attempt is spent; the usage covers every request the turn made and, on success, names the
    model and the role that answered. Raises `EndpointError` when no model can be reached.
    """
    ctx = loop.ctx
    serving = serve_turn_head(loop)
    usage: dict = {"in": 0, "out": 0}
    schema = _turn_schema(loop)
    turndebris.new_turn(loop)
    previous_raw: str | None = None
    attempt = 1
    while attempt <= MAX_SCHEMA_ATTEMPTS:
        try:
            completion = _request(loop, serving, schema, attempt=attempt)
        except EndpointError as exc:
            degrade.recover_transport(loop, serving, exc)
            continue
        fold_usage(usage, completion.usage)
        if completion.provider:
            usage["provider"] = completion.provider
        # Before anything is appended: the messages are still exactly what the provider counted.
        note_prompt_size(loop, serving.ref, completion.usage)
        if completion.stop_reason in REFUSAL_STOPS:   # before the empty test: usually both
            degrade.handle_refusal(loop, serving, completion, attempt=attempt)
            continue
        if completion.is_empty():
            if not degrade.handle_empty(loop, serving, completion, attempt=attempt):
                if attempt == MAX_SCHEMA_ATTEMPTS - 1:
                    schema = None
                time.sleep(1.5 * attempt * retry_base_delay())
                attempt += 1
            continue
        serving.empties = 0
        action, problems = _checked(loop, completion)
        if action is not None and not problems:
            if degrade.intercept_refusal_finish(loop, serving, action):
                continue
            turndebris.drop(loop)
            usage["model"] = f"{serving.ref.endpoint}/{serving.ref.model}"
            usage["role"] = serving.role
            if not serving.keeps_episode:
                ctx.refusal_level = 0
            return action, usage
        raw = completion.text or json.dumps(completion.parsed or {})
        rejection = _Rejection(
            problems, completion, action, attempt, raw,
            repeated=previous_raw is not None and raw.strip() == previous_raw.strip(),
            wire_schema=schemaindex.attempt_was_enforced(schema, serving.endpoint))
        previous_raw = raw
        recalled = _record_rejection(loop, rejection)
        if degrade.intercept_prose_refusal(loop, serving, completion):
            continue
        schema = _correct(loop, rejection, recalled, schema)
        attempt += 1
    ctx.note_schema_forcefail()
    wrongturn.record(ctx, "attempts_exhausted", turn=ctx.turn + 1,
                     detail=f"no action accepted in {MAX_SCHEMA_ATTEMPTS} schema attempts",
                     wire_schema=schemaindex.attempt_was_enforced(schema, serving.endpoint))
    return None, usage
