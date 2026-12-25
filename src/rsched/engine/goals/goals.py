"""The run's GOALS — what a PERSON asked of it, one checkable end state each (`b1`, `b2`, …).

A routine's finish accounts for every open goal; a conversation's goals outlive a reply, and a
reply that declares itself FINAL must meet them all. The run is the SCRIBE, never the author:
each goal carries `quote`, the person's words it came from. The TRANSCRIPT is the record — the
live list is its last whole-ledger snapshot (`replay`), so a resume, a rewind and a branch all
read the goals of the transcript they kept.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.runs.transcript import read_events

#: Open goals at once: a list nobody can hold in mind is not a goal list.
MAX_OPEN = 12
TEXT_MAX = 300
QUOTE_MAX = 300
#: A goal's id: `b1`, `b2`, …
ID_RE = re.compile(r"^b(\d+)$")
#: The `heard` of a goal asked in an EARLIER run: any word written to this one is later.
CARRIED = -1


def blank(gid: str, text: str, quote: str, *, source: str, heard: int, turn: int) -> dict:
    """A fresh open goal. `source` is `person`, `brief` or `carried`; `heard` indexes the person
    text its quote was found in, or is CARRIED.
    """
    return {"id": gid, "text": text[:TEXT_MAX], "quote": quote[:QUOTE_MAX], "source": source,
            "heard": heard, "status": "open", "turn": turn,
            "evidence": "", "disputed": "", "remains": "", "dropped_by": ""}


def seed(brief: str, carried: list[dict] | None = None) -> list[dict]:
    """The ledger a run starts with: what earlier runs left owed (`obligations.carried`), then
    the operator's brief as the next goal.
    """
    ledger = [dict(g) for g in carried or []]
    if brief:
        ledger.append(blank(next_id(ledger), brief, brief, source="brief", heard=0, turn=0))
    return ledger


def replay(events: list[dict], brief: str, carried: list[dict] | None = None) -> list[dict]:
    """The ledger the transcript says: its last snapshot, else the seed."""
    ledger = None
    for ev in events:
        payload = ev.get("payload") or {}
        if ev.get("type") == "observation" and payload.get("kind") == "goal" \
                and isinstance(payload.get("ledger"), list):
            ledger = payload["ledger"]
        elif ev.get("type") == "stopping_update" and isinstance(payload.get("goals"), list):
            ledger = payload["goals"]
    return [dict(g) for g in ledger] if ledger is not None else seed(brief, carried)


def open_goals(ledger: list[dict]) -> list[dict]:
    """The goals neither met nor dropped."""
    return [g for g in ledger if g.get("status") == "open"]


def owed(ledger: list[dict]) -> list[dict]:
    """The open goals in the shape a Done-when line has — what a finish accounts for and what
    the verifier reads a `met` claim against.
    """
    return [{"id": g["id"], "stage": "", "text": g["text"]} for g in open_goals(ledger)]


def next_id(ledger: list[dict]) -> str:
    """The next free `b<n>`. A dropped goal keeps its id: an accounting or a note that named it
    must never come to mean a different goal.
    """
    used = [int(m[1]) for g in ledger if (m := ID_RE.match(str(g.get("id"))))]
    return f"b{max(used, default=0) + 1}"


def find(ledger: list[dict], gid: str) -> dict | None:
    """The goal `gid`, or None."""
    return next((g for g in ledger if g.get("id") == gid), None)


def stamp(ledger: list[dict], verdicts: dict[str, tuple[str, str]], *,
          disputes: dict[str, str] | None = None, waits: dict[str, str] | None = None) -> bool:
    """Write a standing finish's verdicts onto the open goals; True when anything changed. A
    `met` closes the goal with its evidence (and the verifier's unresolved objection, if any);
    an `unmet` leaves it open with what remains, for the next leg and the person to read — and
    with WHO its next move is on (`waits`, from a `b<n> waits on <who>:` entry; a plain `unmet`
    says it is this routine's own again, so the field is cleared).
    """
    changed = False
    for g in open_goals(ledger):
        got = verdicts.get(g["id"])
        if got is None:
            continue
        verdict, note = got
        if verdict == "met":
            g.update(status="met", evidence=note, disputed=(disputes or {}).get(g["id"], ""))
            changed = True
        elif verdict == "unmet":
            g["remains"] = note
            g["waits"] = (waits or {}).get(g["id"], "")
            changed = True
    return changed


def transcript_events(run_dir: Path) -> list[dict]:
    """Every event this run has recorded so far."""
    return read_events(run_dir / "transcript.jsonl", 0)[0]


# ── the prompt ─────────────────────────────────────────────────────────────────────────────────

_MARK = {"open": "○", "met": "✓", "dropped": "✗"}


def _line(goal: dict) -> str:
    out = f"  {_MARK.get(goal['status'], '·')} [{goal['id']}] {goal['text']}"
    if goal["status"] == "open" and goal.get("source") == "carried":
        out += f" · asked {goal.get('since') or 'in an earlier run'}, still owed"
    if goal["status"] == "open" and goal.get("remains"):
        out += f" · last left unmet: {goal['remains']}"
    if goal["status"] == "open" and goal.get("waits"):
        out += f" · waits on {goal['waits']} since {goal.get('waits_since') or 'the last run'}"
    if goal["status"] == "dropped" and goal.get("dropped_by"):
        out += f" · dropped on their words “{goal['dropped_by']}”"
    return out


def listing(ledger: list[dict]) -> str:
    """The whole ledger, one line per goal."""
    return "\n".join(_line(g) for g in ledger) or "  (no goals yet)"


def digest_section(ledger: list[dict], *, conversation: bool) -> str:
    """What the state digest says about the goals at boot — "" for a routine run nobody asked
    anything of.
    """
    if not ledger:
        if not conversation:
            return ""
        return ("GOALS: none yet. When the person asks for work that this one reply will not "
                "settle, transcribe what they asked for with `goal` (verb=set) before you start: "
                "each goal one checkable end state, carrying the words of theirs it came from.")
    shown = [g for g in ledger if g["status"] == "open"] or ledger[-3:]
    rest = len(ledger) - len(shown)
    head = ("GOALS (what the person asked for in this conversation — you keep the list with "
            "`goal`; a reply with `final: true` meets every open one):" if conversation else
            "GOALS (what a person asked of this routine — the operator's brief, anything they "
            "asked for or approved since, and what earlier runs took on and did not finish, "
            "carried until a run meets it; a briefed run answers for these instead of its "
            "recipe's `## Done when`):")
    out = [head, *(_line(g) for g in shown)]
    if rest > 0:
        out.append(f"  (+{rest} met or dropped earlier — `goal` verb=list shows them)")
    return "\n".join(out)
