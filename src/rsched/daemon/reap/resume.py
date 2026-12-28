"""The resumes the reap starts by itself: a finished run holding a stranded message, and a run a
daemon restart killed mid-work.

Three rules hold for each. A DURABLE record comes first, so a refused resume loses nothing — the
next run reads it from the inbox. A repeating condition is CAPPED or needs new input, so it cannot
become a resume loop. A global pause holds them all: the operator wants nothing starting. (The
single retry of a SIGKILLed run is `runner_reap.retry_sigkilled`.)
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from rsched.config import RoutineConfig
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json
from rsched.messages.inbox import file_message
from rsched.runs import isolation
from rsched.runs.registry import RunInfo
from rsched.scheduling import pause

from . import deadchildren

if TYPE_CHECKING:   # the runner imports this package, through its reap
    from rsched.daemon.runner import Runner

log = logging.getLogger("rsched.daemon.reap.resume")

#: How many times one run may be re-opened after restarts killed it. One is too few — a deploy
#: sequence restarts more than once, and none of it is the run's fault — while without a cap a
#: boot-looping daemon would re-open every run on every boot.
RESTART_RESUMES = 3

#: The orphan states a restart resume takes: the run was WORKING. One parked on a person is left
#: closed, since its question stays durable on the Decisions page and re-entering the wait would
#: ask it twice.
RESUMABLE_ORPHAN_STATES = ("queued", "starting", "running")


class RestartOrphan(NamedTuple):
    """A run the boot reap closed out whose cause the shutdown mark established as a restart."""

    cfg: RoutineConfig
    run: RunInfo
    why: str


def resume_for_stranded(runner: Runner, cfg: RoutineConfig) -> None:
    """Resume a finished run for the message that landed too late for it to read. Every refusal
    leaves the message in the inbox.
    """
    if pause.holds_automatic_leg(runner.server, "post-finish inbox wake", cfg.slug):
        return

    async def _wake() -> None:
        rid = await runner.resume_terminal(cfg, reason="converse")
        if not rid:
            log.warning("post-finish inbox sweep could not resume %s: %s — the message stays "
                        "durable for the next run", cfg.slug,
                        isolation.refusal(runner.server, cfg)
                        or "it is active or draining, or its run has not ended")
    runner.spawn(_wake())


def restart_resume_blocker(run: RunInfo) -> str | None:
    """Why this orphan is NOT re-opened after a daemon restart, or None when it is."""
    if run.state not in RESUMABLE_ORPHAN_STATES:
        return f"it was parked ({run.state}), so its question stays durable instead"
    spent = _resumes_spent(run)
    if spent >= RESTART_RESUMES:
        return (f"the daemon has already re-opened it {spent} times "
                f"(cap {RESTART_RESUMES}) — something is restarting repeatedly")
    return None


def resume_all(runner: Runner, orphans: Sequence[RestartOrphan]) -> int:
    """Re-open every restart-killed orphan the boot reap collected; how many resumes were asked
    for. Each on its own: a routine whose dir refuses a write must not strand the ones after it.
    """
    woken = 0
    for cfg, run, why in orphans:
        try:
            woken += resume_after_restart(runner, cfg, run, why)
        except Exception:
            log.exception("restart orphan resume of %s failed", run.run_id)
    if woken:
        log.warning("%d of %d restart-killed runs re-opened at boot", woken, len(orphans))
    return woken


def resume_after_restart(runner: Runner, cfg: RoutineConfig, run: RunInfo,
                         why: str) -> bool:
    """Re-open a run a DELIBERATE daemon restart killed mid-work; True when a resume was asked
    for. The run is already closed out, so False leaves an ordinary `aborted` record.

    An external SIGTERM gives the daemon seconds while a run lasts hours, so the exit cannot wait
    for the work: the work continues on the next boot instead. Never called for a crash, an OOM
    or an unexplained death, where too little is known to start anything again.
    """
    if pause.holds_automatic_leg(runner.server, "restart orphan resume", cfg.slug):
        return False
    if blocker := restart_resume_blocker(run):
        log.warning("restart orphan %s not resumed: %s", run.run_id, blocker)
        return False
    spent = _resumes_spent(run) + 1
    atomic_write_json(_marker(run), {"ts": now_iso(), "resumes": spent, "why": why})
    file_message(cfg.dir,
                 "AUTOMATIC RECOVERY: this run was interrupted mid-turn because the daemon went "
                 f"down ({why}) — not by anything this run did, and not by a budget. It is now "
                 f"resumed in place (automatic resume {spent} of {RESTART_RESUMES}). Re-read the "
                 "transcript for where the work actually stood: the last turn may have been cut "
                 "off before its observation."
                 + deadchildren.note_clause(run.dir)
                 + "\nEnd with an honest authored finish.",
                 source="daemon", via="background")

    async def _wake() -> None:
        refused = runner.resume_blocker(cfg, run.ts)
        rid = await runner.resume(cfg, run.ts, reason="restart-resume")
        if rid:
            log.warning("restart orphan resumed: %s re-opened as %s", run.run_id, rid)
        else:
            log.warning("restart orphan %s could not be resumed: %s — the recovery note stays "
                        "durable in its inbox", run.run_id, refused or "it could not be started")
    runner.spawn(_wake())
    return True


def _marker(run: RunInfo) -> Path:
    """Where a run keeps its restart-resume count: its own dir, so the cap survives the boots
    it counts.
    """
    return run.dir / "restart-resume.json"


def _resumes_spent(run: RunInfo) -> int:
    mark = read_json(_marker(run))
    return int(mark.get("resumes", 0)) if isinstance(mark, dict) else 0
