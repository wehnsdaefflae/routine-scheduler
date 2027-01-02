"""The ACTION SCHEMA section — a compact FIELD INDEX where the wire carries the contract.

Every transport enforces `loop.action_schema` structurally, descriptions included, so dumping
the same object into the prompt pays for the contract twice. What the FLAT schema cannot encode
is which fields belong to which kind; `validate.KIND_FIELDS` does, so the prompt carries that
index and the wire carries the prose. Where the wire enforces nothing — an endpoint whose
`schema_mode` is `none`, a grammar shed mid-run — the full projection is stated instead: in the
composed prompt when any member of the serving chain is unenforced, else as an appended ENGINE
NOTE, because the composed prompt is a caching contract and cannot be rewritten; it is stated again
once compaction has taken it, unless the window is known to be too small for it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from rsched.engine.actions.sidefields import SIDE_FIELDS
from rsched.engine.actions.validate import KIND_FIELDS
from rsched.engine.context import contractnote
from rsched.engine.loop import enginenote, turndebris
from rsched.engine.loop.run_context import RunContext

#: Fields that ride every kind (`background`: every kind that takes it), stated once by the
#: harness instead of per kind.
UNIVERSAL = ("say", "kind", *SIDE_FIELDS, "background")

_TITLE = "# ACTION SCHEMA (your every reply matches this)\n"

_INDEX_HEAD = (_TITLE
               + "Your reply is ONE JSON object. `say` and `kind` are required on every action; "
                 "`note`, `role_swap`, `effort_swap` and `background` are optional on any "
                 "action that takes "
                 "them. Every field's meaning is in the `action` tool's own schema, which this "
                 "request carries and the endpoint enforces — the fields below are which ones "
                 "each kind takes:\n")

#: The one `schema_mode` whose request carries the SCHEMA OBJECT ITSELF, descriptions included;
#: `none` sends no schema.
_CARRYING_MODE = "json_schema"


def carried_on_the_wire(endpoint: object) -> bool:
    """Whether `endpoint`'s schema'd call puts the schema's own descriptions in front of the
    model, so the composed prompt need not repeat them.

    An endpoint with no `schema_mode` at all is the `anthropic` wire, which ALWAYS offers the
    schema as a tool's `input_schema`.
    """
    mode = getattr(endpoint, "schema_mode", None)
    return mode is None or mode == _CARRYING_MODE


def attempt_was_enforced(schema: dict | None, endpoint: object) -> bool:
    """Whether the attempt just made was held to the contract by the PROVIDER.

    Both halves are needed: a schema that was never sent enforces nothing, and a schema sent to
    an endpoint whose mode is `none` is not sent at all. Read at the moment of the attempt — the
    grammar is dropped for a retry and a takeover moves the endpoint.
    """
    return schema is not None and carried_on_the_wire(endpoint)


def chain_carries(chain: Iterable[tuple[object, object]] | None) -> bool:
    """True when EVERY member of a failover chain carries it.

    The whole chain, not the serving head: a fallback advances down it mid-turn and the composed
    prompt cannot be rewritten afterwards. An empty chain answers False, so the fallback is
    always the full text.
    """
    members = list(chain or ())
    return bool(members) and all(carried_on_the_wire(ep) for ep, _ref in members)


def wire_enforces(ctx: RunContext) -> bool:
    """Whether THIS RUN's ORDINARY serving chain carries the schema on the wire.

    The `main` chain with its transitive fallbacks, and NOT the `uncensored` chain: that one is
    typically served schema-free, so asking about it would answer False for every routine. It
    serves only while a refusal back-off window is open, which the engine sees as it happens
    and answers with the appended note (`turn_needs_the_contract`).

    Any failure answers False, so the prompt falls back to carrying the whole contract. Asked
    by the composer and by the loop's construction, so the answer is resolved once per run.
    """
    try:
        if (cached := ctx.wire_enforces_schema) is not None:
            return cached
        answer = chain_carries(ctx.registry.for_model_chain(
            "main", ctx.routine.models, ctx.routine.efforts))
    except Exception:
        return False
    ctx.wire_enforces_schema = answer
    return answer


def _index_alone(loop) -> bool:
    """Whether the field index is all the prompt holds of the contract now. getattr: a loop
    without the schema state is one whose prompt carries the full contract.
    """
    return getattr(loop, "_schema_is_index", False) and not contractnote.stated(loop.messages)


def _would_be_cut(loop, window: int) -> bool:
    """Whether a window of `window` tokens is known to be too small for the contract: the copy in
    the prompt was cut to fit one at least that large. Stated again it would be cut again,
    every turn, and each statement is a transcript record and a rewritten prompt.
    """
    return contractnote.cut(loop.messages) and window <= getattr(loop, "_contract_cut_at", 0)


def turn_needs_the_contract(loop, endpoint: object, window: int) -> bool:
    """Whether THIS turn is about to be served with neither the wire's schema nor the prompt's.

    Three ways that happens to a run whose prompt holds only the index: the uncensored takeover
    hands the turn to a chain the composer did not weigh; repeat-streak shedding has dropped the
    provider grammar for the rest of the run; the next reply alone runs schema-free. Asked at
    the head of every turn, and False while the prompt still holds the note whole, or holds it
    cut because this `window` cannot hold more.
    """
    unenforced = bool(getattr(loop, "_schema_off", False)
                      or getattr(loop, "_shed_schema_turns", 0)
                      or not carried_on_the_wire(endpoint))
    return unenforced and _index_alone(loop) and not _would_be_cut(loop, window)


def send_the_contract(loop, projection: dict, *, before_debris: bool = False) -> None:
    """State the full projection as an ENGINE NOTE, in place of a copy that was cut.

    `before_debris` places the note ahead of this turn's debris, not last (`request_contract`).
    """
    contractnote.drop(loop.messages)
    enginenote.append(loop, (
        "this turn is served without the structured-output grammar, so the action contract "
        "is stated here in full instead of as the field index in your prompt. It is the same "
        "contract either way — the schema your reply must match:\n\n"
        + json.dumps(projection, indent=1, ensure_ascii=False)),
        before=turndebris.head_index(loop) if before_debris else None)


def request_contract(loop, endpoint: object, schema: dict | None, *, window: int) -> None:
    """Keep the contract available before EVERY actual completion request.

    The turn-head check cannot see a schema shed inside the retry loop or a mid-turn endpoint
    switch, so this asks of the schema the attempt will really send. Inside the retry loop the
    last user message is the CORRECTION, which must stay last: the note goes in BEFORE this
    turn's debris when there is any, and is appended when there is none.
    """
    if ((schema is None or not carried_on_the_wire(endpoint)) and _index_alone(loop)
            and not _would_be_cut(loop, window)):
        send_the_contract(loop, loop.action_schema, before_debris=True)


def section(schema: dict, kinds: list[str], ctx: RunContext) -> str:
    """The prompt's ACTION SCHEMA section: the compact index where the wire carries the
    prose, the full dump where it does not. One decision, one place.
    """
    return index(kinds) if wire_enforces(ctx) else full(schema)


def _fields(kind: str) -> tuple[list[str], list[str]]:
    """One kind's own required and optional fields, universals removed."""
    required, optional = KIND_FIELDS[kind]
    return ([f for f in required if f not in UNIVERSAL],
            [f for f in optional if f not in UNIVERSAL])


def index(kinds: list[str]) -> str:
    """`kind: required [optional]`, one line per kind, in the caller's order.

    The caller passes the PROJECTION (`kindsurface.effective_kinds`) — the same narrowing the
    enforced schema gets, so the two cannot disagree.
    """
    lines = []
    for kind in kinds:
        if kind not in KIND_FIELDS:
            continue
        required, optional = _fields(kind)
        tail = f" [{' '.join(optional)}]" if optional else ""
        lines.append(f"- `{kind}`{': ' + ' '.join(required) if required else ':'}{tail}")
    return _INDEX_HEAD + "\n".join(lines)


def full(schema: dict) -> str:
    """The whole projection as JSON, for a run whose wire does not enforce it."""
    return _TITLE + json.dumps(schema, indent=1, ensure_ascii=False)
