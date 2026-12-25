"""Has the USER approved THIS draft? — the `create_routine` confirm gate.

A draft carries a CONFIRM TOKEN, derived from the draft so a design change rotates it, and the
token counts only when the user's OWN words carry it. The evidence is the run's transcript,
which the engine alone writes: a question whose wording carries the token, answered with an
approval, or a user utterance carrying it verbatim. The model's own text is never evidence — a
gate a caller satisfies by writing the right sentence gates nothing — so the token is no secret.
"""

from __future__ import annotations

import hashlib
import json

from rsched.engine.asks.replies import is_approval
from rsched.engine.loop.run_context import RunContext
from rsched.runs.transcript import read_events

from .draft import identity

#: How much of the digest the token shows: long enough that it cannot collide with ordinary
#: prose in an option, short enough to click past.
_TOKEN_CHARS = 10


def token_for(draft: dict) -> str:
    """This draft's confirm token — stable for as long as the draft stands, and different for
    any other draft.

    An IDENTIFIER, not a credential: it says WHICH draft the user approved. It is seeded on the
    draft's whole identity, so a redraft landing in the same second as the one it replaces
    still rotates it and an approval of the old design cannot confirm the new one.
    """
    seed = json.dumps(identity(draft), sort_keys=True, ensure_ascii=False, default=str)
    return "confirm-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:_TOKEN_CHARS]


def _carried(payload: dict, token: str) -> bool:
    """Does this question's own wording — its text or any option — carry the token?"""
    raw = payload.get("options")
    options: list = raw if isinstance(raw, list) else []
    return token in " ".join([str(payload.get("question") or ""),
                              *(str(o) for o in options)])


def approved(events: list[dict], token: str) -> bool:
    """Do these transcript events hold the user's approval of the draft this token names?

    Chronological by construction, so a question is always seen before the answer that settles
    it. An ask-back settles nothing (`intermediate`), and the engine's own injected prose
    (`source: engine` — a budget nudge, an engine note) is not the user speaking.
    """
    carrying: set[str] = set()
    for ev in events:
        payload = ev.get("payload")
        if not isinstance(payload, dict):
            continue
        etype = str(ev.get("type") or "")
        if etype == "question":
            if _carried(payload, token):
                carrying.add(str(payload.get("qid") or ""))
        elif etype == "answer":
            said = str(payload.get("text") or "")
            if payload.get("intermediate"):
                continue
            if token in said:
                return True
            if str(payload.get("qid") or "") in carrying and is_approval(said):
                return True
        elif (etype == "user_injection" and str(payload.get("source") or "") != "engine"
                and token in str(payload.get("text") or "")):
            return True
    return False


def instruction(token: str) -> str:
    """What the run is told to do with the token: the whole contract, where the next call is
    described and in every refusal of one.
    """
    return (f"The confirming call must present this draft's confirm token, `confirm: {token}`, "
            "and the token only counts if the USER's own answer carries it: put the token "
            "verbatim into the APPROVING OPTION of the go-ahead `ask_user` — an option reading "
            f"`Yes, create it — {token}` — so that picking it IS the approval, or let them "
            "write it. An answer to a DIFFERENT question of the same batch, free text that "
            "merely sounds eager, and your own narration are none of them an approval: a "
            "routine nobody approved is the defect this gate exists for.")


def problem(ctx: RunContext, draft: dict, presented: object) -> str:
    """Why this confirming call may NOT materialize — empty when it may.

    Fails CLOSED: an unreadable transcript is not an approval. The refusal names the token,
    because the model needs it to ASK; what it cannot do is answer for the user.
    """
    token = token_for(draft)
    if str(presented or "").strip() != token:
        shown = str(presented or "").strip()
        was = f"presented {shown!r}" if shown else "presented none"
        return (f"This call {was}, and the draft's confirm token is {token!r}. Nothing was "
                f"created. {instruction(token)}")
    # the ROOT run's transcript: every leg of a conversation appends to that one file
    events, _ = read_events(ctx.root_run_dir / "transcript.jsonl")
    if not approved(events, token):
        return ("The token is right, but nothing the USER said carries it: no answer of theirs "
                f"holds {token!r}, and no go-ahead question offering it was answered with a "
                f"yes. Nothing was created. {instruction(token)}")
    return ""
