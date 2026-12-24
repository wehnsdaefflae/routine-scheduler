"""Has the USER approved THIS draft? — the `create_routine` confirm gate (R4101).

A live routine was once created that nobody approved: the run read the free-text line
*"i don't see the account being created yet"* as consent, while the approving option on its own
card was never picked (the same batch asked which e-mail ACCOUNT to use, so the word was
genuinely ambiguous). The gate it passed asked only whether the user had SPOKEN since the
draft — and impatience is speech. The operator's ruling: *"Require an explicit confirm token
for create_routine's second call."*

So the draft carries a CONFIRM TOKEN, and the token only counts when the user's OWN words carry
it. The evidence is this run's TRANSCRIPT, which the engine alone writes:

* a `question` event whose options (or question text) carry the token, settled by an `answer`
  event for that qid that reads as an approval — the user picked the go-ahead option;
* or any user utterance carrying the token verbatim — an `answer`, or a `user_injection` that is
  not the engine's own prose.

An `assistant_action` is never evidence: that is the MODEL's text, and a gate a caller satisfies
by writing the right sentence gates nothing. This is also why the token is not a secret — the
preview hands it to the model openly; what the model cannot do is answer in the user's place.

The token is derived FROM the draft, so a design change — which rewrites the draft and its
`created_at` — rotates it, and an approval of the old draft cannot confirm the new one.

This module also owns where the draft LIVES: the draft's identity and its token are one subject,
and `create_routine` is at its size ceiling.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.asks.interact import is_approval
from rsched.engine.loop.run_context import RunContext
from rsched.runs.transcript import read_events

#: Where a conversation's pending routine draft lives; ONE per conversation, a new slug replaces it.
DRAFT_RELPATH = Path("state") / "routine-draft.json"

#: How much of the digest the token shows. Not a secret (the preview prints it) — long enough
#: that it cannot collide with ordinary prose in an option, short enough to click past.
_TOKEN_CHARS = 10


def draft_path(ctx: RunContext) -> Path:
    return ctx.routine.dir / DRAFT_RELPATH


def load_draft(ctx: RunContext) -> dict | None:
    draft = read_json(draft_path(ctx))
    return draft if isinstance(draft, dict) and draft.get("slug") else None


def token_for(draft: dict) -> str:
    """This draft's confirm token — stable for as long as the draft stands, and different for
    any other draft.

    Derived from the draft's whole IDENTITY (every field the round-trip is about, which is
    exactly what `handle_create_routine` compares a confirming call against) plus the moment it
    was written. So a DESIGN CHANGE rotates it even when the redraft lands in the same second:
    seeding on slug + `created_at` alone left a renamed draft carrying the token the user had
    approved for the old one, which is the very substitution this gate is for. It is an
    IDENTIFIER, not a credential: it says WHICH draft the user approved.
    """
    identity = {k: v for k, v in sorted(draft.items()) if k not in ("pid", "user_replies")}
    seed = json.dumps(identity, sort_keys=True, ensure_ascii=False, default=str)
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
    """What the preview tells the model to do with the token — the whole contract, in one
    clause, at the point where the next call is described.
    """
    return (f"The confirming call must present this draft's confirm token, `confirm: {token}`, "
            "and the token only counts if the USER's own answer carries it: put the token "
            "verbatim into the APPROVING OPTION of the go-ahead `ask_user` — an option reading "
            f"`Yes, create it — {token}` — so that picking it IS the approval, or let them "
            "write it. An answer to a DIFFERENT question of the same batch, free text that "
            "merely sounds eager, and your own narration are none of them an approval: a "
            "routine nobody approved is the defect this gate exists for.")


def round_trip(ctx: RunContext, draft: dict | None, fields: dict, action: dict,
               *, preview) -> dict | None:
    """The whole preview→approval round-trip, in one place: the observation to return, or None
    when this call is CONFIRMED and may materialize.

    Three ways a call is not a confirmation — a first draft, a design change (both (re)write the
    draft, which mints a new token), the drafting reply itself, and an approval that is not the
    user's own. `preview` renders the draft observation (`create_routine._preview_obs`, bound to
    its catalog and settings patterns), which is this module's one caller-shaped dependency.
    """
    if draft is None or any(draft.get(k) != v for k, v in fields.items()):
        record = {**fields, "pid": os.getpid(), "user_replies": ctx.user_replies,
                  "created_at": now_iso()}
        atomic_write_json(draft_path(ctx), record)
        return preview(record, updated=draft is not None)
    if draft.get("pid") == os.getpid() and ctx.user_replies <= draft["user_replies"]:
        # Same reply that drafted it, and nobody has spoken since. Hold, teach.
        return preview(draft, updated=False, blocked_same_leg=True)
    if held := problem(ctx, draft, action.get("confirm")):
        return {"kind": "create_routine", "slug": fields["slug"], "draft": True, "held": held,
                "confirm_token": token_for(draft)}
    return None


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
