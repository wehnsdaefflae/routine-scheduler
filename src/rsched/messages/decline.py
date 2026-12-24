"""A DECLINED decision — the operator's first-class "no": what its answer record says, and what
the asking run is told.

Declining writes the ORDINARY answer payload, so the item leaves the open set and is drained
exactly as an answer is. What it adds is a VALUE, `decision: "declined"`, carried onto the answer
pair a run consumes, so the run matches a token instead of parsing a sentence. The value is
question-scoped on purpose: the access-request decisions (allow/deny × now/forever) each decide
a grant ENTITY and seed a run's grant overlay, which a declined proposal must not.
"""

from __future__ import annotations

from rsched.core.ids import now_iso

#: The answer-record / API-row value.
DECISION = "declined"

#: The answer `text`, which every surface renders, so one wording reaches all of them.
PHRASE = ("declined — the operator read this and said no. It is settled: do not re-propose it "
          "unchanged, and do not treat the absence of an answer as the obstacle")


def payload(qid: str, reason: str = "") -> dict:
    """The answer-file payload for a declined decision — the SAME shape an answer writes.

    `text` is the phrase (plus the operator's reason when he gave one), for a reader that only
    renders text; `decision` is the value, for one that should not have to parse it.
    """
    note = str(reason or "").strip()
    return {"qid": qid, "text": f"{PHRASE}. Reason: {note}" if note else f"{PHRASE}.",
            "decision": DECISION, "reason": note, "intermediate": False,
            "source": "web", "ts": now_iso()}


def declined(obj: dict) -> bool:
    """True when this answer file / answer pair / API row is a decline."""
    return isinstance(obj, dict) and str(obj.get("decision") or "") == DECISION


def carry(pair: dict, answer: dict) -> dict:
    """Copy the decline verdict from an answer FILE onto the answer pair a run consumes.
    Absent when the answer is not a decline, so no reader learns to expect it.
    """
    if declined(answer):
        pair["decision"] = DECISION
        if str(answer.get("reason") or "").strip():
            pair["reason"] = str(answer["reason"]).strip()
    return pair


def digest_line(pair: dict) -> str:
    """The line the asking RUN reads under its answer, or "".

    Worded so it cannot be mistaken for its opposite — a model reads a polite refusal as a
    go-ahead: it names the value, says the item is closed, and says what NOT to do.
    """
    if not declined(pair):
        return ""
    why = str(pair.get("reason") or "").strip()
    return (f"decision: {DECISION} — this proposal was REFUSED, not merely left unanswered. "
            f"Drop it: do not re-propose it unchanged and do not build on it."
            + (f" The operator's reason: {why}" if why else ""))
