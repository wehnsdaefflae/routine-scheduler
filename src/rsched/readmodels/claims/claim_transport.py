"""TRANSPORT METADATA of one recorded attempt — what the records say became of a send (F904).

`claim_audit` judges a run's prose against its own action records. For a channel an effect can
also take outside those records (a message), the records alone settle nothing, so a claim there
was `uncovered` whatever they held. But the records hold more than "a messaging util ran": they
hold WHICH verb ran and what came back. Two readings follow, and both are about one attempt:

- a call that is not a SEND (a `mail read`, a `discord check`, `send --help`) is not evidence
  that anything was sent, so it never supports a claim that something was;
- a send the transport REFUSED — a failing exit, a printed usage, a JSON body saying it did not
  go — is a recorded attempt that failed. A claim that rests on it is decided against the
  records rather than left open, which is still a statement about the records and never one
  that the message did not reach anyone by some other road.

Read from the recorded payload only (`args`, `stdout`, `stderr`, the failure mark the engine
already uses); nothing is fetched and no request body is kept.
"""

from __future__ import annotations

import json

from rsched.engine.observations.observations import is_failure

#: The verbs the messaging utils name a send by (`mail send`, `usenet post`, `android push`).
SEND_VERBS = frozenset({"send", "post", "push"})
_HELP = frozenset({"-h", "--help"})

DELIVERED, REFUSED, NO_OUTCOME = "delivered", "refused", "no outcome"

#: How much of the transport's own words a refusal keeps — the first line, clipped.
DETAIL_CHARS = 120


def is_send(args: object) -> bool:
    """Was this call a SEND — the first argument a send verb, and not a request for help?"""
    words = [str(a) for a in args] if isinstance(args, list) else []
    return bool(words) and words[0] in SEND_VERBS and not _HELP & set(words)


def outcome(observation: dict | None) -> tuple[str, str]:
    """(DELIVERED | REFUSED | NO_OUTCOME, why) for one recorded send.

    REFUSED when the engine marked the call failed, when it printed its usage instead of
    sending (an exit 0 that sent nothing), or when its JSON answer says it did not go.
    """
    if observation is None:
        return NO_OUTCOME, "no outcome is recorded for it"
    stdout = str(observation.get("stdout") or "").strip()
    if is_failure(observation):
        said = str(observation.get("stderr") or stdout or observation.get("error") or "")
        return REFUSED, _first_line(said) or "the call failed"
    if stdout.lower().startswith("usage:"):
        return REFUSED, "it printed its usage and sent nothing"
    try:
        answer = json.loads(stdout)
    except ValueError:
        return DELIVERED, ""
    if isinstance(answer, dict) and (answer.get("ok") is False or answer.get("sent") is False
                                     or answer.get("error")):
        return REFUSED, _first_line(str(answer.get("error") or "its answer says it did not go"))
    return DELIVERED, ""


def _first_line(text: str) -> str:
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    return line if len(line) <= DETAIL_CHARS else line[:DETAIL_CHARS] + "…"
