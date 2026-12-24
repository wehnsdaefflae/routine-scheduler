"""The CLAIM JUDGE's past calls, rebuilt as cases a judge model can be measured on (D259, D266).

The verifier (`engine/finish/verifier.py`) refutes a finish's `met` lines and is never itself
measured. Every refutation it made is in the archive: a finish deferral carrying
`claims_unsupported`, the claim and the judge's objection in its message, and — on the run's next
finish — whether the run conceded the line or re-asserted it (`stopping_update.disputed`). This
module turns one run's events into those cases, with the judge's INPUTS rebuilt as they stood at
that moment: the finish summary, the conversation tail and the action record, through the verifier's
own readers over the replayed conversation, so a re-asked judge reads what the first one read.

Pure: events in, case dicts out. Reading the homes and calling a model are `cli/judge_evals.py`'s.
A sensor deferral (`checks_failed`, engine/finish/exitchecks.py) is not a judge call and is skipped.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

from rsched.engine.loop.history import replay_messages

from . import verifier

#: One objection as `verifier.challenge_message` writes it. A deferral recorded before the
#: payload carried `objections` is read through this; the message is the engine's own output.
OBJECTION_RE = re.compile(
    r"^- \[(?P<id>[^\]\n]+)\] (?P<text>[^\n]*)\n  objection: (?P<evidence>[^\n]*)$", re.MULTILINE)


def objections(payload: dict) -> list[dict]:
    """`[{id, text, evidence}]` one judge deferral objected with — its structured record when
    it has one, else read off its message.
    """
    recorded = payload.get("objections")
    if isinstance(recorded, list):
        return [o for o in recorded if isinstance(o, dict) and o.get("id")]
    return [m.groupdict() for m in OBJECTION_RE.finditer(str(payload.get("message") or ""))]


def is_judge_deferral(event: dict) -> bool:
    payload = event.get("payload") or {}
    return (event.get("type") == "observation" and payload.get("kind") == "finish"
            and bool(payload.get("rejected")) and bool(payload.get("claims_unsupported"))
            and not payload.get("checks_failed"))


def _after(events: list[dict]) -> dict[str, dict]:
    """Per claim id, what the run's next STANDING finish recorded: its verdict, and whether it
    re-asserted the line over the objection (`disputed`).
    """
    update = next(((e.get("payload") or {}) for e in events if e.get("type") == "stopping_update"),
                  None)
    if update is None:
        return {}
    disputed = set(update.get("disputed") or [])
    return {str(cid): {"verdict": str(v), "disputed": cid in disputed}
            for cid, v in (update.get("judged") or {}).items()}


def from_events(run_id: str, events: list[dict]) -> list[dict]:
    """Every judge objection this run met, one case per objected claim."""
    cases: list[dict] = []
    for i, event in enumerate(events):
        if not is_judge_deferral(event):
            continue
        finish = next((e for e in reversed(events[:i]) if e.get("type") == "assistant_action"
                       and (e.get("payload") or {}).get("kind") == "finish"), None)
        if finish is None:
            continue
        messages, _turn, records = replay_messages(events[:i])
        seen = SimpleNamespace(messages=messages, turn_records=records)
        tail, actions = verifier.tail(seen), verifier.actions(seen)
        after = _after(events[i + 1:])
        payload = event.get("payload") or {}
        objected = {str(x) for x in payload.get("claims_unsupported") or []}
        for o in objections(payload):
            if str(o["id"]) not in objected:
                continue
            cases.append({
                "id": f"{run_id}#{event.get('turn')}#{o['id']}", "run_id": run_id,
                "turn": event.get("turn"), "claim": {"id": str(o["id"]), "text": o["text"]},
                "objection": o["evidence"],
                "summary": str((finish.get("payload") or {}).get("summary") or ""),
                "tail": tail, "actions": actions, "after": after.get(str(o["id"]), {})})
    return cases
