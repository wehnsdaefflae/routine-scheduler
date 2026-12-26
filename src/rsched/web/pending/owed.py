"""The operator's decision on work that waits on somebody (`daemon/watches/owed.py` files both
cards): a report nobody owns, and an obligation whose next move is his.

Neither needs a run. A report is settled by a report FROM the operator, so the ledger says who
decided; an obligation is settled in the routine's own file, on the word of the person it waited
for, and the routine's next run reads why it is gone.
"""

from __future__ import annotations

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel

from rsched.config import ServerConfig
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, file_lock, read_json
from rsched.engine.goals import obligations
from rsched.messages import inbox
from rsched.messages.reports import ledger
from rsched.messages.reports.disposal import Disposal
from rsched.readmodels import owed_work


class Choice(BaseModel):
    """What the operator chose: `route` (to the routine `to`) or `close` for a report; `met`,
    `drop` or `keep`, with an optional note, for an obligation.
    """

    choice: Literal["route", "close", "met", "drop", "keep"] = "route"
    to: str = ""
    note: str = ""


#: What the routine is told each decision on its obligation means.
_OBLIGATION_WORDS = {
    "met": "the operator marked it DONE",
    "drop": "the operator DROPPED it — no longer wanted",
    "keep": "the operator says it is still wanted and the next move is his",
}


def decide_report(server: ServerConfig, rec: dict, choice: Choice | None) -> dict:
    """Give an unowned report to a routine, which takes its row over, or close it. No choice
    closes it.
    """
    fields = rec.get("fields") or {}
    rid, title = str(fields.get("report") or ""), str(fields.get("title") or "")
    home = server.routines_home
    if choice is None or choice.choice == "close":
        filed = ledger.file_report(
            home, routine="operator", run_id="decisions-page", title=f"Closed: {title}",
            detail=f"{rid} had no owner for {fields.get('days')} days; the operator closed it.",
            disposal=Disposal(settles=(rid,), closes=True))
        if filed is None:
            raise HTTPException(503, "the report ledger is busy — try again")
        return {"closed": rid}
    if not owed_work.starts_runs(home, choice.to):
        raise HTTPException(400, f"{choice.to!r} is not a routine that runs")
    filed = ledger.file_report(
        home, routine="operator", run_id="decisions-page", target=choice.to,
        target_dir=home / choice.to, supersedes=(rid,), title=f"Yours now: {title}",
        detail=(f"{rid} had no owner for {fields.get('days')} days, so the operator decided on "
                f"the Decisions page that it is {choice.to}'s. Its full text is {rid} in the "
                "ledger."))
    if filed is None:
        raise HTTPException(503, "the report ledger is busy — try again")
    return {"routed": rid, "to": choice.to, "report": filed[1]}


def decide_obligation(server: ServerConfig, rec: dict, choice: Choice | None) -> dict:
    """Settle the obligation as met or dropped, or keep it, which changes nothing in the routine
    and holds the next card off for `owed_work.KEPT_DAYS`. 409 when a run settled it first.
    """
    if choice is None or choice.choice not in _OBLIGATION_WORDS:
        raise HTTPException(400, "an obligation is marked met, dropped, or kept")
    decision, note = choice.choice, choice.note.strip()[:500]
    fields = rec.get("fields") or {}
    slug, ob_id = str(fields.get("routine") or ""), str(fields.get("id") or "")
    routine_dir = server.routines_home / slug
    if decision == "keep":
        _remember_kept(server, fields)
    elif not obligations.settle(routine_dir, ob_id, str(fields.get("from_run") or ""),
                                how="met" if decision == "met" else "dropped", note=note):
        raise HTTPException(409, f"{slug} no longer holds {ob_id} open — a run met or dropped "
                                 "it since the card was filed")
    if (routine_dir / "routine.yaml").is_file():
        said = f" His note: {note}" if note else ""
        inbox.file_message(routine_dir,
                           f"[obligation {ob_id}] “{fields.get('text', '')}” — "
                           f"{_OBLIGATION_WORDS[decision]} on the Decisions page.{said}",
                           via="pending", name=f"pending-{rec['id']}")
    return {"obligation": ob_id, "routine": slug, "decision": decision}


def _remember_kept(server: ServerConfig, obligation: dict) -> None:
    """Under the file's lock: decisions arrive on worker threads, and two unlocked
    read-modify-writes keep one of them.
    """
    path = server.routines_home / owed_work.KEPT_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(path.with_suffix(".lock")):
        stored = read_json(path)
        kept = stored if isinstance(stored, dict) else {}
        atomic_write_json(path, {**kept, owed_work.card_key(obligation): now_iso()[:10]})
