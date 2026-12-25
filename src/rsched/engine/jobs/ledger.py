"""One run's processing LEDGER — which jobs it owes, and the gates that hold it to them.

`boot` computes what is due for a fresh run and writes it into the store's `run` ledger; a
resumed leg reads the ledger back, its open job included. `finish_owed` sets a finish aside while
a due job has no checkpoint, and `close_out` CARRIES what was never checkpointed, so the next run
processes it whatever its gate checks say. The verbs that open and close a job are `ops.py`'s.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from rsched.core.ids import now_iso
from rsched.core.paths import read_json
from rsched.engine.loop import buildskew
from rsched.engine.loop.run_context import RunContext
from rsched.fleet import jobs
from rsched.runs.runkind import is_conversation
from rsched.scheduling.gates import next_gate

from .brief import digest_section

if TYPE_CHECKING:
    from rsched.engine.loop.loop import EngineLoop


def enabled(ctx: RunContext) -> bool:
    """Does this run keep jobs? The setting, at the top level only: a child works on its
    parent's brief and never sees the job kind.

    Read through `engine/loop/buildskew.py`, not off the held policy: at the finish gate, new
    code can meet a policy object from an older build.
    """
    return ctx.depth == 0 and ctx.grants is not None and buildskew.setting_on(ctx, "jobs")


def routine_now(ctx: RunContext) -> datetime:
    """Now on the ROUTINE's calendar, the one the run gate's `dates` checks read."""
    return datetime.now(ZoneInfo(ctx.routine.tz))


def set_open(ctx: RunContext, job: dict | None) -> None:
    """Make `job` the run's focus — its workspace becomes the working directory
    (`RunContext.work_dir`) — or, with None, hand the routine's own back.
    """
    if job is None:
        ctx.job_id, ctx.job_dir = "", None
        return
    ctx.job_id = job["id"]
    ctx.job_dir = jobs.workspace(ctx.routine.dir, job)
    ctx.job_dir.mkdir(parents=True, exist_ok=True)


def outstanding(doc: dict) -> list[dict]:
    """The jobs due in the store's current ledger that have no checkpoint and are still active,
    in due order — the one reading of "owed" every gate here shares.
    """
    ledger = doc.get("run") or {}
    done = ledger.get("done") or {}
    owed = (jobs.find(doc, str(item.get("id"))) for item in ledger.get("due") or [])
    return [job for job in owed if job is not None and job["id"] not in done
            and job.get("state", "active") == "active"]


def _carry_orphaned(doc: dict) -> None:
    """Carry what a previous run owed when it was killed before its `close_out`, exactly as an
    ordinary ending would have.
    """
    ledger = doc.get("run") or {}
    if not ledger.get("run_id") or ledger.get("ended"):
        return
    for job in outstanding(doc):
        job["carry"] = (f"run {ledger['run_id']} stopped before its close-out without "
                        "checkpointing it")


def boot(ctx: RunContext) -> str:
    """Open this run's ledger (fresh) or reload it (resumed), restore an open job, and return
    the digest section. "" when the run keeps no jobs.
    """
    if not enabled(ctx):
        return ""
    now = routine_now(ctx)
    with jobs.editing(ctx.routine.dir) as doc:
        ledger = doc.get("run") or {}
        if ledger.get("run_id") != ctx.run_id:
            _carry_orphaned(doc)
            answers = read_json(ctx.run_dir / "gate.json")
            gate = answers if isinstance(answers, dict) else None
            due, resting = jobs.due_for_run(
                doc, gate=gate,
                checks=next_gate.checks_in_force(list(ctx.routine.run_gate.checks), gate),
                today=now.date(), now=now)
            ledger = {"run_id": ctx.run_id, "started": now_iso(), "due": due,
                      "resting": resting, "done": {}, "open": ""}
            doc["run"] = ledger
    set_open(ctx, jobs.find(doc, str(ledger.get("open") or "")))
    return digest_section(doc)


def finish_owed(loop: EngineLoop) -> str | None:
    """The finish rung: the message a finish is set aside with while a due job has no
    checkpoint, or None. Asked at depth 0 of a scheduled routine (a conversation's reply is no
    schedule's due list), never on the reserved finish turn: a run is never kept alive past its
    budget.
    """
    ctx = loop.ctx
    if not enabled(ctx) or loop._finish_reserved or is_conversation(ctx):
        return None
    doc = jobs.load(ctx.routine.dir)
    if (doc.get("run") or {}).get("run_id") != ctx.run_id:
        return None
    owed = [job["id"] for job in outstanding(doc)]
    if not owed:
        return None
    named = ", ".join(f"{jid} (open)" if jid == ctx.job_id else jid for jid in owed)
    return ("OBSERVATION (finish deferred): GATED PROCESSING — job(s) due this run have no "
            f"checkpoint yet: {named}. Each due job is opened (job verb=open) and closed "
            "with job verb=checkpoint before the run may end; when you set one aside, "
            "checkpoint it with outcome deferred and the reason, and the next run is owed it. "
            "Then finish again.")


def close_out(ctx: RunContext, status: str) -> str:
    """At the run's end: carry what it was owed and did not checkpoint. Returns the line the
    run's summary gains, "" when nothing was carried.
    """
    if not enabled(ctx):
        return ""
    try:
        carried = jobs.carry_unprocessed(ctx.routine.dir, ctx.run_id, f"ended ({status})")
    except OSError:
        return ""
    set_open(ctx, None)
    if not carried:
        return ""
    return (f"\n[Job(s) carried to the next run — due this run and never checkpointed: "
            f"{', '.join(carried)}.]")
