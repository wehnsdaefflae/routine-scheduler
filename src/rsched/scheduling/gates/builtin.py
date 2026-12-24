"""The gate's BUILT-IN reasons: work by construction, asked before any check and never
configured away — inbox freight, a waiting answer, a shared-store note, a job due by its own
clock. (The other built-in reasons, a last run that did not finish ok and a changed recipe,
are `baseline`'s.) Each is read in the gate's killable preparation child, never on the daemon's
event loop.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from rsched.config import RoutineConfig, ServerConfig
from rsched.core.paths import read_json
from rsched.fleet import jobs, sharedstores
from rsched.messages import answerfile
from rsched.messages import inbox as inbox_mod
from rsched.permissions.capabilities import effective_settings, normalize_capabilities


def pending_inbox(directory: Path) -> bool:
    """Does freight wait in the inbox? The ONE inbox predicate of the gate, fail-open like
    every gate read: a `msg-*` file it cannot parse is work.

    A CLOSURE (`closes: true`, a report reply ending a thread this routine started) is not
    freight: it asks nothing, and it waits for a run the gate does admit, bounded by the
    `max_quiet` backstop.
    """
    return inbox_mod.has_pending_messages(directory, include_closures=False,
                                          on_unparseable=True)


def pending_answers(directory: Path) -> bool:
    """Does a person's answer to one of this routine's questions wait to be read?

    An answer never STARTS a run, but once the schedule has fired an unread one is work for
    that fire. Only an answer the run would actually consume counts — one carrying text, not
    held for the operator, to a question still pending: a stray answer file no run will ever
    read would otherwise admit every fire forever.
    """
    inbox = directory / "inbox"
    if not inbox.is_dir():
        return False
    for path in inbox.glob("answer-*.json"):
        obj = read_json(path)
        if not isinstance(obj, dict) or "text" not in obj or answerfile.held(obj):
            continue
        qid = str(obj.get("qid") or path.stem.removeprefix("answer-"))
        if (directory / "questions" / "pending" / f"{qid}.json").is_file():
            return True
    return False


def pending_notes(cfg: RoutineConfig, server: ServerConfig) -> bool:
    """Does a note from a routine sharing one of its stores wait for this one? A note is
    delivered at the addressee's next boot, so a skip here would hold a teammate's hand-off
    until something else admitted a run.
    """
    return any(any(sharedstores.notes_dir(store, cfg.slug).glob("note-*.json"))
               for store in sharedstores.stores_of(server.routines_home, cfg.fs_write_roots))


def keeps_jobs(cfg: RoutineConfig) -> bool:
    """Does this routine keep jobs? Then its checks are asked even when a built-in reason
    already decided "run": which jobs have work is what its run needs from them.
    """
    return effective_settings(normalize_capabilities(cfg.capabilities)[0])["jobs"] == "on"


def jobs_clock_reason(cfg: RoutineConfig, checks: list[dict] | None = None) -> str:
    """Why a job is due by its OWN clock — work an earlier run left, a wake date that came, a
    quiet limit passed, a job no check watches — or "". Such a job admits the fire whatever
    the checks say: nothing else would ever bring the routine back for it.

    `checks` are the ones this fire asks (the routine's own when None): a run-written gate that
    stops watching a job leaves it unwatched, and an unwatched job is due by its own clock.
    """
    now = datetime.now(ZoneInfo(cfg.tz))
    watched = list(cfg.run_gate.checks) if checks is None else checks
    due = jobs.clock_due(cfg.dir, watched, today=now.date(), now=now)
    if not due:
        return ""
    return "job(s) due by their own clock: " + "; ".join(f"{tid} ({why})" for tid, why in due)


def reason(cfg: RoutineConfig, server: ServerConfig, checks: list[dict], *,
           inbox: bool, jobs_on: bool) -> str:
    """The first built-in reason this fire is work, or "". `inbox` is `pending_inbox`, read
    by the caller already, which answers the inbox-only race guard with it too.
    """
    if inbox:
        return "pending inbox"
    if pending_answers(cfg.dir):
        return "an answer to one of its questions is waiting to be read"
    if pending_notes(cfg, server):
        return "a note from a routine sharing one of its stores is waiting"
    return jobs_clock_reason(cfg, checks) if jobs_on else ""
