"""Claim verification — a second look at what a finish says it MET.

The accounting makes a run answer for every line it owes but cannot check whether a `met` is
TRUE. So ONE judge call on the `tool_call` role — a fresh context, not the run's own — is asked,
per line claimed `met`, whether the run's record supports it: its action record
(`loop.turn_records`, one line per turn, which survives compaction) beside the tail of its
conversation. FAIL-OPEN at every level: it refutes only when confident the record contradicts
the claim, and an unavailable endpoint, an unparseable answer or an unmentioned claim accepts.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from rsched.core.schema_guard import SchemaViolation, extract_json
from rsched.engine.context.compaction import _digest_line

from . import claim_screen

if TYPE_CHECKING:
    from rsched.config.models import ModelRef
    from rsched.endpoints.base import Completion
    from rsched.endpoints.instrument import InstrumentedEndpoint

log = logging.getLogger("rsched.verifier")

#: How much of the run's own conversation the judge reads (the tail; the head is orientation).
TAIL_CHARS = 12_000
#: How much of the ACTION RECORD it reads — the cheaper, more complete evidence source. Its
#: MIDDLE is elided first: an outcome's evidence is as likely early as late.
ACTIONS_CHARS = 24_000
CONDITION_CAP = 400

VERDICT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["verdicts"],
    "properties": {"verdicts": {
        "type": "array",
        "description": "one entry per claim you were given, in the same order",
        "items": {
            "type": "object", "additionalProperties": False,
            "required": ["id", "supported", "evidence"],
            "properties": {
                "id": {"type": "string", "description": "the claim's id, e.g. d1 or g1"},
                "supported": {
                    "type": "boolean",
                    "description": "true = the transcript SHOWS the run doing what the claim "
                                   "says, or you are not certain it does not; false ONLY when "
                                   "the transcript positively contradicts the claim or shows "
                                   "the work was never attempted. When in doubt answer true"},
                "evidence": {
                    "type": "string",
                    "description": "the specific action or observation you relied on; when "
                                   "supported is false, what is missing or contradicts it"},
            }}}},
}


def tail(loop: Any) -> str:
    """The run's own recent conversation, oldest-last-N-chars, system message excluded."""
    parts = [str(m.get("content") or "") for m in loop.messages if m.get("role") != "system"]
    return "\n\n".join(parts)[-TAIL_CHARS:]


def actions(loop: Any) -> str:
    """Every action this run took, one line per turn — `turn <n>: <kind> <brief> — say: "…"`.

    Read from `loop.turn_records` (rebuilt on resume, survives compaction), rendered by the
    compaction digest's own line builder. Over the cap the MIDDLE goes, with a line counting
    the dropped turns.
    """
    records = getattr(loop, "turn_records", None) or []
    lines = []
    for r in records:
        try:
            lines.append(_digest_line(r))
        except (KeyError, TypeError):
            continue        # a malformed record is not evidence; it must not break the judge
    if not lines:
        return ""
    text = "\n".join(lines)
    if len(text) <= ACTIONS_CHARS:
        return text
    half = ACTIONS_CHARS // 2
    head, end = text[:half], text[-half:]
    kept = head.count("\n") + end.count("\n") + 1
    return (f"{head}\n… {max(0, len(lines) - kept)} further turns elided from the middle "
            f"of this record …\n{end}")


def _prompt(claims: list[dict], summary: str, tail_text: str, actions_text: str = "") -> str:
    lines = "\n".join(
        f"- [{c['id']}] {c['text'][:CONDITION_CAP]}"
        + (f"\n  note: {c['hint']}" if c.get("hint") else "")
        for c in claims)
    return (
        "Another agent has just finished a job and claims it MET the outcomes below. Your ONLY "
        "task is to check each claim against what the agent actually DID.\n\n"
        "Judge by the ACTIONS and their results — a file written, a command run and what it "
        "returned, a message sent, a record advanced — matching the identifiers the claim is "
        "about. A claim is supported when the actions amount to the outcome, whatever words "
        "the agent used for it; a claim is NOT refuted merely because some step you would have "
        "taken is absent, or because a procedure document went unread.\n\n"
        "Answer `supported: true` when the record shows the agent doing what the claim says — "
        "or when you simply cannot tell. Answer `supported: false` ONLY when the record "
        "positively contradicts the claim, or shows the work was never attempted at all. The "
        "conversation below is only its TAIL and the action record may have its middle elided, "
        "so absence of evidence is NOT evidence of absence: if the work could plausibly have "
        "happened in what you cannot see, answer true. A wrong `false` strands a finished job "
        "and teaches the agent that conceding is cheaper than being right; a wrong `true` "
        "costs nothing but a stale mark a human can correct. Be generous.\n\n"
        f"OUTCOMES THE AGENT CLAIMS ARE MET:\n{lines}\n\n"
        "ITS FINISH SUMMARY — a two-part summary by contract, `**Process:**` (how the run "
        "went) then `**Work:**` (the task: the outcome with its numbers, its conditions and "
        "consequences). A claim about what the summary SAYS is met wherever the summary says "
        f"it, and the outcome's place is the `**Work:**` part:\n{summary.strip()[:4000]}\n\n"
        + (f"WHAT IT DID — one line per turn, its own action record:\n{actions_text}\n\n"
           if actions_text else "")
        + f"ITS TRANSCRIPT (tail):\n{tail_text}")


def hinted(claims: list[dict], entered: set[str]) -> list[dict]:
    """The same claims, each carrying a `hint` where one applies — a note the judge reads under
    that claim. Non-mutating.

    The one hint: the line's producing stage was never entered (no read of `stages/<name>.md`,
    no `state/phase.json` naming it). That measures module re-reads, not work done, so a hint
    informs the judgement and never makes one.
    """
    return [{**c, "hint": (f"the run never entered the stage `{c['stage']}` that this recipe "
                           "says produces this outcome (no read of its module, no phase cursor "
                           "naming it) — which can also mean it knew the procedure already, so "
                           "judge it by the actions, not by this")}
            if c.get("stage") and c["stage"] not in entered else c
            for c in claims]


def _verdicts(completion: Completion) -> list | None:
    """The judge's verdict list, or None when its reply carries none.

    Read from the endpoint's native parse, else out of the reply TEXT — OpenAI-compatible
    adapters leave `parsed` None, and reading `parsed` alone would accept every claim unread.
    """
    parsed = completion.parsed
    if parsed is None:
        try:
            parsed = extract_json(completion.text or "")
        except SchemaViolation:
            return None
    verdicts = parsed.get("verdicts") if isinstance(parsed, dict) else None
    return verdicts if isinstance(verdicts, list) else None


def ask(endpoint: InstrumentedEndpoint, ref: ModelRef, claims: list[dict], summary: str,
        tail_text: str, actions_text: str, *, purpose: str) -> tuple[list | None, Completion]:
    """ONE judge call: the prompt, schema and reading a finish uses, so an eval of a judge model
    (`cli/judge_evals.py`) asks exactly what a run is asked. `(verdicts or None, completion)`.
    """
    completion = endpoint.complete(
        [{"role": "user", "content": _prompt(claims, summary, tail_text, actions_text)}],
        model=ref.model, schema=VERDICT_SCHEMA, effort=ref.effort, temperature=ref.temperature,
        max_tokens=ref.max_tokens, purpose=purpose, kind="llm_action")
    return _verdicts(completion), completion


def refutations(verdicts: list, claims: list[dict]) -> list[dict]:
    """The claims a verdict list REFUTES, as `[{id, text, evidence}]` — only an explicit,
    well-formed `supported: false` on a line actually claimed counts.
    """
    by_id = {c["id"]: c for c in claims}
    out = []
    for v in verdicts:
        if not isinstance(v, dict) or v.get("supported") is not False:
            continue
        claim = by_id.get(str(v.get("id") or ""))
        if claim is not None:
            out.append({"id": claim["id"], "text": claim["text"],
                        "evidence": str(v.get("evidence") or "").strip()
                        or "the transcript does not show this being done"})
    return out


def refuted(loop: Any, claims: list[dict], summary: str) -> list[dict]:
    """The claims (`[{id, text}]`) the run's own record does not support, as `[{id, text,
    evidence}]` — empty when there is nothing to check, when every claim stands, or when the
    check could not run at all. Never raises: a verifier that can break a run is worse than no
    verifier.

    The decision-model screen runs FIRST and, for a routine it may answer for, replaces the
    judge call when every claim clears its threshold (`claim_screen`). A claim may carry a
    `hint` (`hinted`), read by the judge under that claim.
    """
    if not claims:
        return []
    ctx = loop.ctx
    slug = ctx.routine.slug
    tail_text = tail(loop)
    screen = claim_screen.ask(ctx, claims, summary, tail_text)
    if claim_screen.may_skip_judge(slug, [screen.get(str(c["id"])) for c in claims]):
        log.info("finish: the claim screen answered for the prose judge (%s, %d claim(s))",
                 slug, len(claims))
        claim_screen.record(ctx, claims, summary, tail_text, set(), screen=screen,
                            judge_skipped=True)
        return []
    try:
        endpoint, ref = ctx.registry.for_model("tool_call", ctx.routine.models,
                                               ctx.routine.efforts)
        verdicts, completion = ask(endpoint, ref, claims, summary, tail_text, actions(loop),
                                   purpose="finish · verify claims")
    except Exception as exc:
        # fail-open, loudly: whatever went wrong, the run's word stands and the log says why
        log.warning("finish: could not verify the met claims (%s) — accepting them", exc)
        return []
    ctx.add_usage(completion.usage)
    if verdicts is None:
        # An EMPTY reply is the judge not answering at all, which is not "answered without a
        # verdict list". Both fail open, so this log line is the only place the two differ.
        log.warning("finish: the claim judge %s — accepting the met claims unchecked",
                    "returned an EMPTY completion (stop_reason=%s)"
                    % (completion.stop_reason or "unreported") if completion.is_empty()
                    else "answered without a verdict list")
        return []
    out = refutations(verdicts, claims)
    # the screen's probabilities are handed over rather than asked for a second time
    claim_screen.record(ctx, claims, summary, tail_text, {str(c["id"]) for c in out},
                        screen=screen or None, judge_skipped=False)
    return out


def challenge_message(items: list[dict]) -> str:
    """What the run is told when a claim is refuted — the objection and how to overturn it.

    It names what overturns the objection in the judge's own terms — the ACTIONS and their
    identifiers — so a run with the evidence cites it instead of conceding a false `unmet`.
    """
    lines = "\n".join(f"- [{i['id']}] {i['text']}\n  objection: {i['evidence']}" for i in items)
    return ("OBSERVATION (finish deferred): a check of your own record does not support "
            "every line your accounting marks met.\n" + lines
            + "\n\nEither do the missing work and finish again, or — if the check is wrong, "
              "which it can be, since it reads only a tail of your conversation and a "
              "one-line-per-turn record — finish again with the SAME verdict and CITE THE "
              "ACTIONS: which turns produced the outcome, what they returned, and the "
              "identifiers that match (a file written, a command's result, a record "
              "advanced). Pointing at your own actions is how this verdict is overturned, and "
              "it is the right answer whenever you have them: do not concede a line you did "
              "the work for. You will not be asked twice — a repeated verdict stands, and the "
              "disagreement is recorded for the user.")
