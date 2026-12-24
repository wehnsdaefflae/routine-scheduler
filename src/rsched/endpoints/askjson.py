"""One schema-valid JSON object from the SYSTEM MODEL, for a flow it may not fail.

What the console asks on a person's behalf (a routine's description, a settings
recommendation) sits in front of someone waiting on a form, where "pick it yourself" is an
acceptable answer and an error is not. So nothing here raises: no object comes with the reason.
"""

from __future__ import annotations

import json

from rsched.config import ServerConfig
from rsched.core.schema_guard import SchemaViolation, parse_reply, validate

from .base import Completion, Message
from .registry import EndpointRegistry
from .subcall import EmptyReplyError, subcall

ASK_TIMEOUT_S = 120

#: One retry: a model that cannot produce the shape twice will not on a third try either.
ATTEMPTS = 2


def ask_json(server: ServerConfig, prompt: str, schema: dict, *,
             purpose: str) -> tuple[dict | None, str]:
    """`(object, "")`, or `(None, why)`. A reply that breaks the schema is shown back to the
    model with the violation, once.

    `why` is "unavailable" (no system model, or its endpoint failed), "empty" (it answered with
    nothing, which no reworded prompt fixes) or "malformed" (no answer fit the schema).
    """
    try:
        endpoint, ref = EndpointRegistry(server).for_system()
    except Exception:
        return None, "unavailable"
    messages: list[Message] = [{"role": "user", "content": prompt}]
    for _attempt in range(ATTEMPTS):
        try:
            completion = subcall(endpoint, ref, messages, schema=schema, timeout=ASK_TIMEOUT_S,
                                 purpose=purpose, kind="suggest")
        except EmptyReplyError:
            return None, "empty"
        except Exception:
            return None, "unavailable"
        try:
            return _checked(completion, schema), ""
        except SchemaViolation as exc:
            shown = completion.text or json.dumps(completion.parsed, ensure_ascii=False)
            messages.append({"role": "assistant", "content": shown[:2000]})
            messages.append({"role": "user", "content":
                             f"Invalid: {exc}. Reply again with ONLY the JSON object."})
    return None, "malformed"


def _checked(completion: Completion, schema: dict) -> dict:
    """The reply's object, held to `schema` however it arrived: a provider's native schema mode
    hands back `parsed` without enforcing it.
    """
    if completion.parsed is None:
        return parse_reply(completion.text, schema)
    if problems := validate(completion.parsed, schema):
        raise SchemaViolation(problems)
    return completion.parsed
