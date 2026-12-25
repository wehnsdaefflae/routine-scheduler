"""The `job` action: one function per verb, each editing the store under its lock.

One job is open at a time, and opening one moves the run's working directory to its workspace;
its checkpoint opens the next due job in the same observation. A checkpoint of a job whose
recipe has a `## Done when` carries an accounting of those lines, judged as a finish's is.
Every verb answers with its WHOLE message, so a resumed leg replays exactly what was read.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.core.ids import now_iso
from rsched.engine.finish import accounting
from rsched.engine.loop.run_context import RunContext
from rsched.fleet import jobs
from rsched.library import donewhen

from .brief import job_line, open_briefing, recipe_text
from .ledger import enabled, outstanding, routine_now, set_open

if TYPE_CHECKING:
    from rsched.engine.loop.loop import EngineLoop


def _obs(verb: str, message: str, **extra) -> dict:
    return {"kind": "job", "verb": verb, "message": message, **extra}


def _refuse(verb: str, message: str) -> dict:
    return {"kind": "job", "verb": verb, "rejected": True, "reason": message}


def _is_due(ledger: dict, jid: str) -> bool:
    return any(item.get("id") == jid for item in ledger.get("due") or [])


def handle_job(loop: EngineLoop, action: dict) -> dict:
    """Route one `job` action to its verb."""
    ctx = loop.ctx
    verb = str(action.get("verb") or "")
    if not enabled(ctx):
        return _refuse(verb, "this routine keeps no jobs (the job layer is off)")
    return _VERBS[verb](ctx, action)


def _list(ctx: RunContext, _action: dict) -> dict:
    doc = jobs.load(ctx.routine.dir)
    ledger = doc.get("run") or {}
    due = {d.get("id") for d in ledger.get("due") or []}
    done = ledger.get("done") or {}
    rows = []
    for job in doc["jobs"]:
        mark = ("OPEN" if job["id"] == ctx.job_id else
                f"done this run ({done[job['id']]})" if job["id"] in done else
                "DUE" if job["id"] in due else job.get("state", "active"))
        rows.append(f"- [{mark}] {job_line(job)} · workspace {jobs.workspace_rel(job)}/"
                    + (f" · carried: {job['carry']}" if job.get("carry") else ""))
    return _obs("list", "\n".join(rows) or "(no jobs yet — create one with verb=create)")


def _create(ctx: RunContext, action: dict) -> dict:
    jid = str(action["id"])
    rel = str(action.get("path") or "").strip()
    if rel and (why := jobs.workspace_problem(rel)):
        return _refuse("create", why)
    with jobs.editing(ctx.routine.dir) as doc:
        if jobs.find(doc, jid) is not None:
            return _refuse("create", f"a job {jid!r} already exists — update it instead")
        job = jobs.new_job(jid, str(action["title"]).strip(), str(action["brief"]).strip(),
                           by=ctx.run_id, workspace=rel,
                           quiet_days=action.get("quiet_days"),
                           wake=str(action.get("wake") or ""),
                           state=str(action.get("state") or "active"))
        doc["jobs"].append(job)
    jobs.workspace(ctx.routine.dir, job).mkdir(parents=True, exist_ok=True)
    return _obs("create", f"job {jid!r} created ({job['state']}), workspace "
                f"{jobs.workspace_rel(job)}/. It is not due this run unless you open it; "
                "from the next run on its clock and gate checks decide.", id=jid)


def _update(ctx: RunContext, action: dict) -> dict:
    jid = str(action["id"])
    changed = []
    with jobs.editing(ctx.routine.dir) as doc:
        job = jobs.find(doc, jid)
        if job is None:
            return _refuse("update", f"no job {jid!r} (job verb=list shows them)")
        state = action.get("state")
        if state and state != job.get("state", "active") and jid == ctx.job_id:
            return _refuse("update", f"{jid!r} is open — checkpoint it before changing its "
                           "state")
        if (rel := str(action.get("path") or "").strip()) and (why := jobs.workspace_problem(
                rel)):
            return _refuse("update", why)
        if rel and jid == ctx.job_id:
            return _refuse("update", f"{jid!r} is open — checkpoint it before moving its "
                           "workspace")
        for field, value in (("title", action.get("title")), ("brief", action.get("brief")),
                             ("workspace", rel or None), ("state", state),
                             ("quiet_days", action.get("quiet_days"))):
            if value not in (None, ""):
                job[field] = value
                changed.append(field)
        if "wake" in action:
            if action["wake"]:
                job["wake"] = str(action["wake"])
            else:
                job.pop("wake", None)
            changed.append("wake")
        if state in ("paused", "done"):
            job.pop("carry", None)
            ledger = doc.get("run") or {}
            if _is_due(ledger, jid):
                ledger.setdefault("done", {})[jid] = state   # a decision settles it this run
        job["updated"] = now_iso()
    return _obs("update", f"job {jid!r} updated: {', '.join(changed) or 'nothing changed'}.",
                id=jid)


def _open(ctx: RunContext, action: dict) -> dict:
    jid = str(action.get("id") or "")
    with jobs.editing(ctx.routine.dir) as doc:
        ledger = doc.setdefault("run", {})
        if ctx.job_id and ctx.job_id != jid:
            return _refuse("open", f"job {ctx.job_id!r} is still open — checkpoint it first "
                           "(outcome deferred, saying why, if you are setting it aside)")
        job = jobs.find(doc, jid) if jid else next(iter(outstanding(doc)), None)
        if job is None:
            return _refuse("open", f"no job {jid!r} (job verb=list shows them)" if jid
                           else "no due job is left unprocessed this run")
        if job.get("state", "active") != "active":
            return _refuse("open", f"job {job['id']!r} is {job.get('state')} — update its "
                           "state to active first if there is work for it")
        if not _is_due(ledger, job["id"]):
            ledger.setdefault("due", []).append({"id": job["id"], "why": ["opened by the run"]})
        ledger["open"] = job["id"]
    set_open(ctx, job)
    return _obs("open", open_briefing(ctx, job, ledger), id=job["id"])


def _checkpoint(ctx: RunContext, action: dict) -> dict:
    jid = str(action["id"])
    outcome = str(action.get("outcome") or "")
    with jobs.editing(ctx.routine.dir) as doc:
        job = jobs.find(doc, jid)
        if job is None:
            return _refuse("checkpoint", f"no job {jid!r} (job verb=list shows them)")
        if ctx.job_id and ctx.job_id != jid:
            return _refuse("checkpoint", f"job {ctx.job_id!r} is the open one — checkpoint "
                           "it first; jobs are processed one at a time")
        owed = donewhen.parse(recipe_text(jobs.workspace(ctx.routine.dir, job)))
        verdicts = accounting.parse(action.get("accounting"))
        if owed and outcome != "deferred":
            found = accounting.problems(
                verdicts, owed, [], arrived=accounting.arrived(action.get("accounting")))
            if any(found.values()):
                return _refuse("checkpoint", (
                    f"the checkpoint's `accounting` did not answer: {accounting.gaps(found)}. "
                    "Carry one entry per line of the job recipe's Done when — `d<n> met: "
                    "<evidence>`, `d<n> unmet: <what remains>`, `d<n> not due: <how "
                    "established>` — then checkpoint again (outcome deferred needs none)."))
        jobs.record_checkpoint(job, run_id=ctx.run_id, outcome=outcome,
                                summary=str(action["summary"]),
                                accounting=list(action.get("accounting") or []),
                                wake=action.get("wake"), today=routine_now(ctx).date())
        ledger = doc.setdefault("run", {})
        ledger.setdefault("done", {})[jid] = outcome
        nxt = next(iter(outstanding(doc)), None)
        ledger["open"] = nxt["id"] if nxt else ""
    set_open(ctx, nxt)
    head = f"job {jid!r} checkpointed ({outcome})."
    if nxt is not None:
        return _obs("checkpoint", head + " The next due job opens now — the working "
                    "directory moved to its workspace.\n\n" + open_briefing(ctx, nxt, ledger),
                    id=jid, opened=nxt["id"])
    return _obs("checkpoint", head + " Every due job is processed; the working directory is "
                "the routine's own again. Do the routine's closing steps, then finish.", id=jid)


def _delete(ctx: RunContext, action: dict) -> dict:
    jid = str(action["id"])
    if jid == ctx.job_id:
        return _refuse("delete", f"{jid!r} is open — checkpoint it first")
    with jobs.editing(ctx.routine.dir) as doc:
        job = jobs.find(doc, jid)
        if job is None:
            return _refuse("delete", f"no job {jid!r}")
        doc["jobs"] = [t for t in doc["jobs"] if t["id"] != jid]
        doc["deleted"] = [{**job, "deleted": now_iso(), "deleted_by": ctx.run_id},
                          *(doc.get("deleted") or [])][:jobs.DELETED_KEEP]
        ledger = doc.get("run") or {}
        if _is_due(ledger, jid):
            ledger.setdefault("done", {})[jid] = "deleted"
    return _obs("delete", f"job {jid!r} deleted from the list; its workspace "
                f"{jobs.workspace_rel(job)}/ stays on disk.", id=jid)


_VERBS = {"list": _list, "create": _create, "update": _update, "open": _open,
          "checkpoint": _checkpoint, "delete": _delete}


def format_job(obs: dict, kind: str) -> str | None:
    """The observation wording for `job` — the handler wrote the whole message."""
    if kind != "job":
        return None
    return f"OBSERVATION (job {obs.get('verb')}): {obs.get('message', '')}"
