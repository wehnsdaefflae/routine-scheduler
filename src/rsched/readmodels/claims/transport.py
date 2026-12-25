"""What the records say became of one messaging call: whether it was a SEND at all, and whether
its transport refused it.

A `mail read` or a `send --help` is no evidence that anything was sent, and a refused send is a
recorded attempt that failed — a statement about these records, never that the message reached
nobody by some other road. Only the recorded payload is read.
"""

from __future__ import annotations

import json

from rsched.engine.observations.outcome import is_failure
from rsched.engine.reminders.provenance import SEND_VERBS

_HELP = frozenset({"-h", "--help"})

#: How much of the transport's own words a refusal keeps — the first line, clipped.
REASON_CHARS = 120


def is_send(args: object) -> bool:
    """Was this call a SEND — the first argument a send verb, and not a request for help?"""
    words = [str(a) for a in args] if isinstance(args, list) else []
    return bool(words) and words[0] in SEND_VERBS and not _HELP & set(words)


def refusal(observation: dict) -> str:
    """Why the transport refused one recorded send, or "" when nothing says it did.

    Refused when the engine marked the call failed, when it printed its usage instead of
    sending (an exit 0 that sent nothing), or when its JSON answer says it did not go.
    """
    stdout = str(observation.get("stdout") or "").strip()
    if is_failure(observation):
        said = str(observation.get("stderr") or stdout or observation.get("error") or "")
        return _first_line(said) or "the call failed"
    if stdout.lower().startswith("usage:"):
        return "it printed its usage and sent nothing"
    try:
        answer = json.loads(stdout)
    except ValueError:
        return ""
    if isinstance(answer, dict) and (answer.get("ok") is False or answer.get("sent") is False
                                     or answer.get("error")):
        return _first_line(str(answer.get("error") or "")) or "its answer says it did not go"
    return ""


def _first_line(text: str) -> str:
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    return line if len(line) <= REASON_CHARS else line[:REASON_CHARS] + "…"
