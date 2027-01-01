"""What follows a run's process: the live reap of one that ended, and the boot reap of the runs a
dead daemon left claiming to be alive.

The live reap closes out a run whose engine could not, releases its place in the active map, and
then does what had to wait for that: the wake for a message the run never read, the edits queued
while it was active, retention. Every path releases the map entry — it is what refuses the next
fire, and what a pending restart waits on.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Coroutine
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.config import RoutineConfig
from rsched.core import leftovers
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json
from rsched.messages import channels, inbox
from rsched.runs import registry, retention
from rsched.runs.deathcause import classify_cause
from rsched.settings import pending_edits

from . import restart
from .active_runs import ActiveRun
from .engine_process import notable_stderr, pid_alive
from .reap import orphan_cause, resume
from .reap.closeout import aclose_out, close_out

if TYPE_CHECKING:   # the runner drives this module
    from .runner import Runner

log = logging.getLogger("rsched.daemon.runner_reap")


async def finish_despite_cancel(work: Coroutine[None, None, None]) -> None:
    """Run `work` to its end however often the caller is cancelled meanwhile."""
    task = asyncio.create_task(work)
    while not task.done():
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.shield(task)
    task.result()


async def reap_owning(runner: Runner, run: ActiveRun, cfg: RoutineConfig, stderr: bytes) -> None:
    """Finalize one ended run, keeping ownership of it through a cancel: a reap abandoned halfway
    would leave the run registered, and nothing else releases it.
    """
    await finish_despite_cancel(reap(runner, run, cfg, stderr))


async def reap(runner: Runner, run: ActiveRun, cfg: RoutineConfig, stderr: bytes) -> None:
    """Finalize one ended run and release its place in the active map — AFTER the close-out, so
    a run never reads as gone while its status.json and result.md are still being written.
    """
    try:
        await _reap(runner, run, cfg, stderr)
    finally:
        runner.active.pop((run.home, run.slug), None)


async def _reap(runner: Runner, run: ActiveRun, cfg: RoutineConfig, stderr: bytes) -> None:
    if run.cancelled and run.proc is None:
        return   # aborted while queued: the abort closed the status out, and nothing ran
    rc = run.proc.returncode if run.proc else None
    info = registry.read_run(run.run_dir, run.slug)
    if info.state in (*registry.ACTIVE_STATES, "unknown"):
        await _close_out_dead(runner, run, cfg, rc, stderr)
        info = registry.read_run(run.run_dir, run.slug)
    elif notable := notable_stderr(stderr):
        # A clean finish drops its stderr, and with it a warning that repeats every run.
        log.warning("engine-run routine=%s run=%s finished but logged: %s",
                    run.slug, run.run_id, notable)
    if runner.center is not None:
        runner.center.close_process(
            run.run_id,
            error=(info.summary[:200] if info.state in ("failed", "aborted") else None))
    runner.bus.publish({"event": "run_finished", "routine": run.slug, "run_id": run.run_id,
                        "state": info.state, "summary": info.summary[:300]})
    log.info("run_finished routine=%s run=%s rc=%s state=%s",
             run.slug, run.run_id, rc, info.state)
    # Only a CLEAN finish wakes for a message it never read: resuming a failed run on its own
    # leftover invites a crash loop, and an abort was somebody stopping it.
    if (info.state == "finished" and info.outcome != "skipped"
            and stranded_input(cfg.dir, run.home)):
        log.info("post-finish inbox sweep: user input stranded — resuming %s", run.slug)
        resume.resume_for_stranded(runner, cfg)
    apply_pending_edits(runner, cfg, run.slug)
    prune_runs(runner, cfg)


async def end_leftovers(run: ActiveRun, cfg: RoutineConfig) -> None:
    """THE NET under the run guard: end every process that still carries this run's mark now
    that its engine is gone. The guard has normally left none; one that died with its engine
    (a SIGKILL to their group) left whatever the run had started. The runner calls it before
    it frees the run's slot: what is still running uses what the slot stands for.
    """
    mark = leftovers.run_mark(str(cfg.dir), run.run_ts)
    left = await asyncio.to_thread(leftovers.end, lambda: leftovers.marked(mark))
    if left:
        log.warning("leftover_processes routine=%s run=%s ended=%d: %s",
                    run.slug, run.run_id, len(left), leftovers.describe(left))


async def _close_out_dead(runner: Runner, run: ActiveRun, cfg: RoutineConfig, rc: int | None,
                          stderr: bytes) -> None:
    """Write the ending of a run whose engine died without one, and retry it if the kernel killed
    it. The peak memory is named because it is what tells an out-of-memory kill from another. A run
    the daemon ended as stuck is not retried: it would meet the same step again.
    """
    hwm = _last_vm_hwm_kb(run.run_dir)
    hwm_note = f"; peak memory VmHWM={hwm} kB" if hwm else ""
    if run.stalled:
        await aclose_out(runner.server.routines_home, run.run_dir, run.run_id,
                         f"This run was stuck: {run.stalled}.", rc=rc, vm_hwm_kb=hwm,
                         cause="stalled")
        return
    await aclose_out(runner.server.routines_home, run.run_dir, run.run_id,
                     f"engine exited rc={rc} without a finish "
                     f"({stderr.decode('utf-8', 'replace')[-400:].strip() or 'no stderr'}"
                     f"{hwm_note})",
                     user_cancel=run.user_cancel, rc=rc, vm_hwm_kb=hwm)
    if rc == -9 and not run.user_cancel:
        retry_sigkilled(runner, run, cfg, hwm)


def _last_vm_hwm_kb(run_dir: Path) -> int | None:
    """The dead engine's peak resident memory, as its last status.json write sampled it."""
    st = read_json(run_dir / "status.json")
    if not isinstance(st, dict):
        return None
    try:
        val = st.get("vm_hwm_kb")
        return int(val) if val else None
    except (TypeError, ValueError):
        return None


def stranded_input(routine_dir: Path, home: str) -> bool:
    """Is there input a finished run is re-opened for: a USER message it never read or, in a
    CONVERSATION only, an answer to one of its questions filed during its last turn?

    Every other delivery has its own wake policy. A routine's answer waits for its next fire by
    design; a conversation has no next fire, so an answer left there would wait forever.
    """
    if inbox.has_pending_messages(routine_dir, vias=channels.USER_MESSAGE_VIAS):
        return True
    pending = routine_dir / "questions" / "pending"
    return home == "conversations" and any(
        (pending / a.name.removeprefix("answer-")).is_file()
        for a in (routine_dir / "inbox").glob("answer-*.json"))


def prune_runs(runner: Runner, cfg: RoutineConfig) -> None:
    """Apply the routine's run retention in a thread: it deletes whole run dirs and compresses
    transcripts, which on the loop would hold every request and tick. It never touches the
    newest dirs, so there is no live run to serialize it against.
    """
    async def _prune() -> None:
        try:
            await asyncio.to_thread(retention.apply_retention, cfg.dir, cfg.slug, cfg.keep_runs)
        except OSError as exc:
            log.warning("retention failed for %s: %s", cfg.slug, exc)

    runner.spawn(_prune())


def retry_sigkilled(runner: Runner, run: ActiveRun, cfg: RoutineConfig, hwm: int | None) -> None:
    """Resume a run the KERNEL killed, in place and ONCE: the marker, written first, keeps a run
    that dies the same way again from looping.

    The note makes the resumed leg say what happened. That leg takes it as fact, so the note names
    memory only where the measured peak does not rule it out. A pause does not hold this retry.
    """
    marker = run.run_dir / "sigkill-retry.json"
    if marker.exists():
        log.warning("sigkill retry already spent for %s — run stays failed", run.run_id)
        return
    atomic_write_json(marker, {"ts": now_iso(), "rc": -9, "vm_hwm_kb": hwm})
    if classify_cause(-9, vm_hwm_kb=hwm) == "oom_kill":
        hwm_note = f", peak memory {hwm} kB" if hwm else ""
        diagnosis = (f"{hwm_note} — likely out-of-memory. Avoid repeating whatever ballooned "
                     "memory (huge file reads, giant observations)")
    else:
        diagnosis = (f" Peak memory was only {hwm} kB, far below this host's RAM, so this was "
                     "NOT an out-of-memory kill — something else sent the signal (a supervisor "
                     "stop, a deploy, a manual kill). Do not spend this leg avoiding memory use")
    # `background` is the one channel a resumed leg's boot drains.
    inbox.file_message(
        cfg.dir,
        f"AUTOMATIC RECOVERY: this run's previous leg was killed (rc=-9, no authored "
        f"finish).{diagnosis}. This is the single automatic retry. Reassess from the "
        "transcript where the work stood, and end with an honest authored finish even "
        "if that means partial.", source="daemon", via="background")

    async def _wake() -> None:
        refused = runner.resume_blocker(cfg, run.run_ts)
        rid = await runner.resume(cfg, run.run_ts, reason="sigkill-retry")
        if rid:
            log.warning("sigkill auto-resume: %s resumed as %s", run.run_id, rid)
        else:
            log.warning("sigkill auto-resume of %s refused: %s — the recovery note stays durable "
                        "in the inbox", run.run_id, refused or "it could not be started")
    runner.spawn(_wake())


def apply_pending_edits(runner: Runner, cfg: RoutineConfig, slug: str) -> None:
    """Replay the web edits queued while this run was active, now that no run writes the same
    files. A failing edit is logged, never raised: the run is already finalized. The scheduler's
    next rescan picks a changed schedule up.
    """
    try:
        rows = pending_edits.apply_pending(cfg.dir, runner.server.routines_home, slug)
    except OSError as exc:
        log.warning("pending-edit replay failed for %s: %s", slug, exc)
        return
    if not rows:
        return
    ok = sum(1 for r in rows if r.get("ok"))
    log.info("pending-edit replay for %s: %d applied, %d failed", slug, ok, len(rows) - ok)
    for r in rows:
        if not r.get("ok"):
            log.warning("pending edit (%s) failed for %s: %s",
                        r.get("kind"), slug, r.get("error"))


def recover_orphans(runner: Runner, catalog: dict[str, registry.RoutineInfo],
                    resumable: list[resume.RestartOrphan] | None = None) -> int:
    """At boot: close out every run that claims to be alive and whose pid is dead; how many.

    The cause is READ, never assumed: a dead pid looks the same after a restart, a crash and a
    kernel kill. The mark a deliberate shutdown leaves says `daemon_restart`; without one, each
    orphan's own evidence decides (`reap/orphan_cause`). They end `aborted`, not `failed`, since
    nothing about the routine failed.

    `resumable` collects the runs a RESTART killed, for the caller to re-open: a wake needs a
    running loop and this function does not. Any other death says too little to start on.
    """
    orphans = [(info, r) for info in catalog.values() for r in info.runs
               if r.state in registry.ACTIVE_STATES and not pid_alive(r.pid)]
    if not orphans:
        return 0   # leaves the mark, which reading consumes, to a pass that finds an orphan
    cause, why = _shutdown_cause(runner.server.routines_home)
    fixed = 0
    for info, r in orphans:
        r_cause, r_why = orphan_cause.refine(r, cause, why)
        try:
            close_out(runner.server.routines_home, r.dir, r.run_id,
                      f"orphaned: process gone at daemon boot — {r_why}",
                      status="aborted", cause=r_cause)
        except OSError as exc:   # one dir that refuses the write must not strand the rest
            log.warning("orphan %s could not be closed out: %s", r.run_id, exc)
            continue
        fixed += 1
        log.warning("orphan closed: %s (cause=%s)", r.run_id, r_cause)
        if resumable is not None and r_cause == "daemon_restart":
            resumable.append(resume.RestartOrphan(info.cfg, r, r_why))
    return fixed


def _shutdown_cause(routines_home: Path) -> tuple[str, str]:
    """`(cause, sentence)` from the shutdown mark, which this consumes."""
    mark = restart.read_shutdown_mark(routines_home)
    if mark is None:
        return "unknown", orphan_cause.UNRECORDED
    return ("daemon_restart",
            f"daemon restart ({mark.get('reason') or 'requested'} at {mark.get('ts')})")
