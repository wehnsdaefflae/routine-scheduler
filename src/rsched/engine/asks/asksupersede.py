"""`ask_user`'s `supersedes`: a new decision that REPLACES open ones, its own or another routine's.

A run that finds an open decision wrong — its own earlier card, or one another routine filed —
had one move: file a correction and ask the operator in prose to decline the original by qid.
Naming the replaced cards on the new record lets the page link the two instead, so nobody
declines a card by hand.

Two owners, two moments, and the asymmetry is the design:

* the asking routine's OWN card is withdrawn at filing (`withdraw.SUPERSEDED_BY`, the same
  record move as the operator's supersede route): the routine that filed it takes it back.
* ANOTHER routine's card is only NAMED. One routine never takes another's question off the page
  on its own judgment; the operator ACCEPTING the replacement does (`web/decision_supersede`),
  and declining the replacement leaves the original standing.

A target must be an open record with no answer queued and no run parked on it: an answered card
is the operator's word, and a blocking one is a live run's wait.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.paths import read_json
from rsched.messages import answerfile, questions, withdraw

#: Where an open record lives, relative to its routine's dir.
_PENDING = ("questions", "pending")


def _homes(ctx) -> list[Path]:
    server = ctx.server
    return [Path(h) for h in (server.routines_home, server.conversations_home,
                              server.background_home) if h]


def _locate(ctx, qid: str) -> list[Path]:
    """Every routine dir holding `qid` as an open record, the asker's own first."""
    own = Path(ctx.root_routine_dir)
    if (own.joinpath(*_PENDING) / f"{qid}.json").is_file():
        return [own]
    return [p.parents[2] for home in _homes(ctx) if home.is_dir()
            for p in home.glob(f"*/questions/pending/{qid}.json")]


def _problem(ctx, qid: str) -> str:
    """Why `qid` cannot be replaced, or "" when it can."""
    found = _locate(ctx, qid)
    if not found:
        return f"{qid} is not an open decision (answered, withdrawn, or no such qid)"
    if len(found) > 1:
        return f"{qid} is open in {len(found)} routines — it cannot be told apart"
    record = read_json(found[0].joinpath(*_PENDING) / f"{qid}.json")
    if isinstance(record, dict) and record.get("mode") == "blocking":
        return f"{qid} parks a live run, which is waiting on it"
    if answerfile.path(found[0], qid).exists():
        return f"{qid} is already answered — read the answer instead of replacing it"
    return ""


def resolve(ctx, ids: object) -> tuple[list[str], str]:
    """(the qids to replace, or an error) — every one checked BEFORE anything is filed, so a
    bad name refuses the ask whole rather than filing a card that replaces nothing.
    """
    raw = [ids] if isinstance(ids, str) else ids if isinstance(ids, list) else []
    wanted = list(dict.fromkeys(str(i).strip() for i in raw if str(i).strip()))
    problems = [p for qid in wanted if (p := _problem(ctx, qid))]
    if problems:
        return [], ("`supersedes` names decisions that cannot be replaced: "
                    + "; ".join(problems) + ". Re-emit without them.")
    return wanted, ""


def fold_own(ctx, new_qid: str, ids: list[str]) -> str:
    """Withdraw the asker's OWN named cards now, superseded by `new_qid`; return the note the
    observation carries — what was withdrawn, and what waits on the operator's acceptance.
    """
    own_dir = Path(ctx.root_routine_dir)
    took, waits = [], []
    for qid in ids:
        record = read_json(own_dir.joinpath(*_PENDING) / f"{qid}.json")
        if not isinstance(record, dict):
            waits.append(qid)
            continue
        if answerfile.path(own_dir, qid).exists():
            continue           # answered since `resolve`: his word stands
        event = withdraw.stamp(f"replaced by {new_qid}, filed by the same routine", by=new_qid)
        try:
            questions.archive_withdrawn(own_dir, qid, record, event, key=withdraw.SUPERSEDED_BY)
        except ValueError:
            continue
        questions.drop_pending(own_dir, qid)
        took.append(qid)
    said = f" It REPLACES {', '.join(took)}: withdrawn now." if took else ""
    if waits:
        said += (f" {', '.join(waits)} belong to another routine: each is withdrawn when the "
                 "user accepts this card, and stays if they decline it — do not ask them to "
                 "decline it themselves.")
    return said
