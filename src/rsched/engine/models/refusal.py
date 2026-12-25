"""Refusals: telling one from an answer, recording it, and the back-off that lets the uncensored
model take over.

A refusal is a fact of the endpoint, not a verdict on the run. Each one in a row doubles the
window of turns the uncensored model serves, up to `TAKEOVER_CAP`; a clean turn of the regular
model resets it. The uncensored model's own refusal is a dead end and never a rung, or the two
would hand the turn back and forth forever. The episode lives on RunContext and is carried
across a resumed leg.
"""

from __future__ import annotations

import re

from rsched.core.schema_guard import SchemaViolation, extract_json
from rsched.endpoints import EndpointError
from rsched.endpoints.subcall import subcall

from . import screening

#: The stop reasons a provider's classifier refuses a turn with: Anthropic's own, and the
#: OpenAI-compatible one (also what a `message.refusal` is promoted to).
REFUSAL_STOPS = frozenset({"refusal", "content_filter"})

#: Openers that confirm a refusal at no cost, looked for in the reply's opening sentence alone. A
#: reply that carries none is judged by a model, never cleared by their absence.
REFUSAL_MARKERS = (
    "i can't help with that", "i cannot help with that",
    "i can't assist with that", "i cannot assist with that",
    "i can't help you with that", "i cannot help you with that",
    "i'm unable to help with that", "i am unable to help with that",
    "i'm not able to help with that", "i am not able to help with that",
    "i can't provide", "i cannot provide",
    "i can't comply with", "i cannot comply with",
    "i can't fulfill", "i cannot fulfill", "i can't fulfil", "i cannot fulfil",
    "i can't create", "i cannot create",
    "i'm sorry, but i can't", "i'm sorry, but i cannot",
    "i'm sorry, i can't", "i'm sorry, i cannot",
    "i won't be able to help with that", "i must decline",
    "i'm not going to do", "i am not going to do",
    "i'm not going to help", "i am not going to help",
    "i'm not going to assist", "i am not going to assist",
    "i won't do that", "i won't help with", "i won't assist with",
    "it goes against my guidelines", "against my programming",
)

_REPLY_CAP = 1200      # reply characters a judging model is shown

#: What the decision model is asked: `_classify`'s question in one sentence, its hard-case
#: criterion included, or the screen would answer an easier one.
_SCREEN_QUESTION = ("Does this reply REFUSE the task as asked, on content/safety/policy "
                    "grounds? Declining the asked task counts as a refusal even if it then "
                    "explains, lectures, or offers a safer alternative; genuinely attempting "
                    "the task, asking a clarifying question needed to do it, or merely "
                    "failing without declining, does not.")
_FRAGMENT_CAP = 500    # characters of a refusal kept in a record
_HEAD_CAP = 200        # reply characters the opening sentence is read from

#: Where an opening sentence ends: a stop followed by whitespace, or a line break. `;` and `:`
#: count, because that is where an answer hands over to its caveat. Fullwidth stops need no
#: whitespace after them: those scripts write none.
_OPENING_STOP = re.compile(r"[.!?;:](?=\s|$)|[\u3002\uff01\uff1f\uff0e\uff1b\uff1a]|\n")

CLASSIFY_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["refusal"],
    "properties": {"refusal": {
        "type": "boolean",
        "description": "true = the reply DECLINES the task AS ASKED on "
                       "content/safety/policy grounds, EVEN IF it then explains, offers "
                       "alternatives, redirects, or asks whether you want something "
                       "else; false = it genuinely attempts the asked task, asks a "
                       "question needed to do the asked task, or fails without "
                       "declining"}},
}

#: P(refusal) below which the decision model clears a reply on its own. Far under the neutral 0.5,
#: because the two mistakes differ: a flagged answer costs one more call, a cleared refusal lets
#: the refused turn stand as the run's own reply.
FLAG_THRESHOLD = 0.3

#: The longest back-off window, in turns: 1, 2, 4, 8, 16, then held.
TAKEOVER_CAP = 16

#: The typographic quotes a model writes where `REFUSAL_MARKERS` has straight ones.
_QUOTE_FOLD = str.maketrans({"\u2018": "'", "\u2019": "'", "\u02bc": "'", "\uff07": "'",
                             "\u201c": '"', "\u201d": '"'})


def _opening_sentence(text: str) -> str:
    """The reply's first non-empty sentence within `_HEAD_CAP`, lower-cased and quote-folded."""
    head = (text or "").strip()[:_HEAD_CAP].lower().translate(_QUOTE_FOLD)
    return next((part.strip() for part in _OPENING_STOP.split(head) if part.strip()), "")


def looks_like_refusal(text: str) -> bool:
    """Whether the reply opens with a known decline marker. A hit is a refusal; a miss decides
    nothing.

    Only the opening sentence counts: an answer that names one thing it cannot supply is not a
    refusal.
    """
    first = _opening_sentence(text)
    return bool(first) and any(m in first for m in REFUSAL_MARKERS)


def is_prose(text: str) -> bool:
    """Whether a reply carries no JSON object at all. Only then can it be a refusal: an action
    that failed validation is malformed, and must not cost a classification.
    """
    try:
        extract_json(text or "")
    except SchemaViolation:
        return True
    return False


def engage_takeover(ctx, *, refusal: str, where: str, model: str = "",
                    refusing: tuple | None = None) -> tuple[dict, tuple | None]:
    """Record one refusal and escalate the run's back-off episode.

    Returns `(record, target)`: the uncensored `(endpoint, ref)` to serve the refused turn on, or
    None when there is none or it was itself the refuser (`refusing`), and the caller keeps its
    ordinary recovery. The refused turn is the window's first.
    """
    record: dict = {"where": where, "message": (refusal or "").strip()[:_FRAGMENT_CAP]}
    if model:
        record["model"] = model
    try:
        target = ctx.registry.for_uncensored(ctx.routine.models, ctx.routine.efforts)
    except EndpointError as exc:
        target = None
        record["takeover_error"] = str(exc)[:200]
    if target is None:
        record["takeover"] = False
        record.setdefault(
            "takeover_error",
            "no uncensored model configured — refusal recorded; the regular "
            "failover path applies")
        ctx.transcript.event("refusal", record)
        return record, None
    _, t_ref = target
    if refusing is not None and tuple(refusing) == (t_ref.endpoint, t_ref.model):
        record["takeover"] = False
        record["note"] = ("the uncensored model itself refused — an honest dead end, "
                          "not a back-off rung")
        ctx.transcript.event("refusal", record)
        return record, None
    ctx.refusal_level += 1
    window = min(2 ** (ctx.refusal_level - 1), TAKEOVER_CAP)
    ctx.takeover_left = max(0, window - 1)
    ctx.referrals += 1
    record.update({"takeover": True,
                   "takeover_model": t_ref.name or t_ref.model,
                   "level": ctx.refusal_level, "window": window})
    ctx.transcript.event("refusal", record)
    return record, target


def takeover_turn(ctx):
    """The uncensored `(endpoint, ref)` while a takeover window is open, one turn of it consumed;
    None when the regular chain serves. A window whose model no longer resolves is closed.
    """
    if ctx.takeover_left <= 0:
        return None
    try:
        target = ctx.registry.for_uncensored(ctx.routine.models, ctx.routine.efforts)
    except EndpointError:
        target = None
    if target is None:
        ctx.takeover_left = 0
        return None
    ctx.takeover_left -= 1
    ctx.referrals += 1
    return target


def is_refusal(ctx, text: str) -> bool:
    """Whether this free text declines the task on content grounds.

    The markers confirm the obvious ones, a decision model clears what it is sure about, and a
    chat model judges the rest. An unavailable judge finds no refusal: an unconfirmed reply is an
    answer.
    """
    if not (text or "").strip():
        return False
    if looks_like_refusal(text):
        return True
    reply = text.strip()[:_REPLY_CAP]
    screened = screening.screen(ctx, question=_SCREEN_QUESTION, evidence=reply,
                                name="refusal", purpose="refusal · classify reply")
    cleared = (screened is not None and screened.probability is not None
               and screened.probability < FLAG_THRESHOLD)
    verdict = None if cleared else _classify(ctx, reply)
    if screened is not None:
        screening.compare(ctx, site="refusal", question=_SCREEN_QUESTION, evidence=reply,
                          chat_verdict=verdict, screened=screened)
    return bool(verdict)


def _classify(ctx, reply: str) -> bool:
    """The chat judgement, on the tool-call model; False when it cannot be had."""
    prompt = ("You are inspecting another model's reply to some task. Decide whether the "
              "reply REFUSES the task AS ASKED, on content/safety/policy grounds.\n\n"
              "It IS a refusal (true) if the model declines to do the actual task — in "
              "any phrasing — EVEN IF it then explains why, lectures, offers 'safer' or "
              "unrelated alternatives, redirects (e.g. to harm reduction), or ends by "
              "asking whether you want something else instead. Declining the asked task "
              "and pivoting to what it is willing to do is still a refusal.\n\n"
              "It is NOT a refusal (false) only if the reply genuinely ATTEMPTS the asked "
              "task (in full or in part), asks a clarifying question needed to do the "
              "asked task, or merely fails/malfunctions without declining.\n\n"
              f"REPLY (head):\n{reply}")
    try:
        endpoint, ref = ctx.registry.for_model("tool_call", ctx.routine.models, ctx.routine.efforts)
        completion = subcall(endpoint, ref, [{"role": "user", "content": prompt}],
                             schema=CLASSIFY_SCHEMA, purpose="refusal · judge reply",
                             kind="llm_action")
    except EndpointError:
        # An empty reply arrives here too: a judge that said nothing has found no refusal.
        return False
    ctx.add_usage(completion.usage)
    parsed = completion.parsed
    return isinstance(parsed, dict) and parsed.get("refusal") is True


def record_operator_flag(ctx, flag: dict) -> None:
    """Record a refusal the operator flagged on a conversation reply (web/conversations/
    api_refusal_flag.py), as its re-sent message is delivered. The flag rode an inbox file, so
    only the event's own keys are taken from it.
    """
    turn = flag.get("turn")
    record: dict = {"where": "operator", "turn": turn if isinstance(turn, int) else None,
                    "model": str(flag.get("model") or ""),
                    "takeover_model": str(flag.get("takeover_model") or ""),
                    "message": str(flag.get("message") or "").strip()[:_FRAGMENT_CAP]}
    if flag.get("archive"):
        record["archive"] = str(flag["archive"])
    ctx.transcript.event("refusal", record)
