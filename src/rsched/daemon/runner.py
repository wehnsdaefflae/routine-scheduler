"""Starting and supervising runs: one engine subprocess per run, at most one run per routine.

A fire claims a run dir and queues; the process is spawned once a slot of its pool is free. The
pools are separate, so cron load never queues a chat reply and a long background job starves
neither, and a run parked on a person gives its slot back. Every supervised run ends in the reap
(`runner_reap`), whatever happened to it, because only the reap releases its place in `active`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime, timedelta
from pathlib import Path

from rsched.config import RoutineConfig, ServerConfig, rolechecks
from rsched.core.ids import now_iso
from rsched.core.ids import run_ts as make_run_ts
from rsched.core.paths import atomic_write_json, read_json
from rsched.health.log import filed_within, log_health_event
from rsched.runs import brief as brief_file
from rsched.runs import isolation, registry
from rsched.scheduling.gates import admission

from . import active_runs, engine_process, runner_reap
from .active_runs import ActiveRun
from .events import EventBus
from .llm_tailer import tail_llm_sidecar
from .llm_tasks import TaskCenter

log = logging.getLogger("rsched.runner")


#: How many consecutive seconds `_claim_run_dir` tries: far beyond any real burst of fires for
#: one routine.
_CLAIM_TRIES = 60

#: How often a live run's status.json is read to learn whether it is parked on a person.
STATUS_POLL_S = 2.0

#: The slots of the conversation pool and of the background-task pool. The cron pool is
#: `max_concurrent_runs`.
INTERACTIVE_SLOTS = 3
BACKGROUND_SLOTS = 2

#: The model roles whose staleness refuses a fire: only those a run cannot avoid resolving. The
#: other roles resolve only if the run makes such a call, so refusing over one would stop a
#: routine that works; `rsched validate` reports them all.
FIRE_BLOCKING_ROLES = ("main",)

#: The refusals only a change of configuration ends: every fire is refused until then.
_STANDING_CAUSES = frozenset({"stale_role", "isolation"})

#: The fires asked for again at every tick until one starts: a background task's request and the
#: lane member at the cursor. Filed each time, their standing refusal would bury the stream.
_RETRIED_REASONS = frozenset({"detached", "lane"})
_RETRIED_REFUSAL_HOURS = 24

_PARKED_STATES = ("waiting_user", "paused")


def _claim_run_dir(runs: Path) -> tuple[str, Path]:
    """A run dir nobody has used: the run-ts of now, or of the next free second.

    A run-ts has one-second resolution, and a gate skip ends within one. Making the dir is the
    claim, so a fire in the same second can never overwrite the run before it.
    """
    now = datetime.now(UTC)
    runs.mkdir(parents=True, exist_ok=True)
    for bump in range(_CLAIM_TRIES):
        ts = make_run_ts(now + timedelta(seconds=bump))
        try:
            (runs / ts).mkdir()
        except FileExistsError:
            continue
        return ts, runs / ts
    raise RuntimeError(f"no free run directory under {runs} within {_CLAIM_TRIES}s of now")


class Runner:
    """Owns every live run of the three homes: `active` by (home, slug), a slot pool per kind,
    and `draining`, which refuses new runs while the daemon is on its way out.
    """

    def __init__(self, server: ServerConfig, bus: EventBus,
                 center: TaskCenter | None = None) -> None:
        self.server = server
        self.bus = bus
        self.center = center   # a run is a process there, its LLM calls the children
        self.semaphore = asyncio.Semaphore(server.max_concurrent_runs)
        self._supervisors: set[asyncio.Task[None]] = set()
        self.interactive_semaphore = asyncio.Semaphore(INTERACTIVE_SLOTS)
        self.background_semaphore = asyncio.Semaphore(BACKGROUND_SLOTS)
        self.active: active_runs.ActiveMap = {}
        self.draining = False

    def home_of(self, cfg: RoutineConfig) -> str:
        """Which home this routine's runs live in: half of the `active` key, and what chooses
        the slot pool.
        """
        return active_runs.home_of(self.server, cfg.dir)

    def _sem_for(self, cfg: RoutineConfig) -> asyncio.Semaphore:
        return {"background": self.background_semaphore,
                "conversations": self.interactive_semaphore}.get(
                    self.home_of(cfg), self.semaphore)

    def is_active(self, home: str, slug: str) -> bool:
        return (home, slug) in self.active

    def active_states(self) -> list[str]:
        """The state of each live run, for the restart decision."""
        return active_runs.states(self.active.values())

    def active_view(self) -> dict[str, dict[str, str]]:
        """What `/api/status` publishes about live runs."""
        return active_runs.status_fields(self.active)

    def _log_refused_fire(self, cfg: RoutineConfig, reason: str, cause: str, why: str) -> None:
        """File a refused fire, which otherwise leaves no trace at all.

        An overrun or a drain is ordinary outside the cron path, so those are filed for the
        schedule alone. A standing cause refuses every fire until somebody changes the config, so
        it is filed whatever the reason, once a day where the fire is retried. A disabled routine
        is the operator's own switch and is never filed.
        """
        standing = cause in _STANDING_CAUSES
        if cause == "disabled" or (not standing and reason != "schedule"):
            return
        if reason in _RETRIED_REASONS and filed_within(
                self.server.routines_home, "fire_refused", cfg.slug, _RETRIED_REFUSAL_HOURS):
            return
        if standing:
            detail = (f"{reason} fire refused — {why}; no run started, so there is no "
                      f"half-booted run to explain")
        else:
            detail = (f"scheduled fire refused ({cause}) — no run started this fire; "
                      f"a routine refused across several fires is going dark")
        log_health_event(
            self.server.routines_home, "fire_refused",
            routine=cfg.slug, run_id="", detail=detail)

    def fire_blocker(self, cfg: RoutineConfig) -> tuple[str, str] | None:
        """Why `fire` would start no run — `(cause, why)` — or None when it would proceed.
        `cause` is the token the health event records, `why` the operator's sentence.

        The one place that decides, for `fire` and for the console alike, so no refusal is
        reported with a cause that is not the real one. A stale `main` is refused here because
        the run would die on its first turn; no run dir exists yet, so nothing is left behind.
        """
        if not cfg.enabled:
            return ("disabled", f"{cfg.slug} is disabled — choose a schedule before starting it")
        if self.draining:
            return ("draining", "the daemon is draining for a restart")
        if live := self.active.get((self.home_of(cfg), cfg.slug)):
            return ("overrun",
                    f"another run of {cfg.slug} is already active ({live.run_id})")
        if why := isolation.refusal(self.server, cfg):
            return ("isolation", why)
        blocking = {role: name for role, name in (cfg.models or {}).items()
                    if role in FIRE_BLOCKING_ROLES}
        if problem := rolechecks.roles_problem(self.server, blocking):
            return ("stale_role", problem)
        return None

    async def fire(self, cfg: RoutineConfig, *, reason: str = "schedule",
                   brief: str = "") -> str | None:
        """Queue a run and return its id, or None when `fire_blocker` names a reason not to.
        `brief` is the operator's one line for a run started by hand; it is on disk before the
        engine exists, which reads it at boot.
        """
        if blocker := self.fire_blocker(cfg):
            cause, why = blocker
            log.info("fire_refused routine=%s reason=%s cause=%s", cfg.slug, reason, cause)
            self._log_refused_fire(cfg, reason, cause, why)
            return None
        ts, run_dir = _claim_run_dir(cfg.dir / "runs")
        if brief.strip():
            brief_file.write(run_dir, brief)
        return self._launch(cfg, ts, run_dir, reason)

    def _launch(self, cfg: RoutineConfig, ts: str, run_dir: Path, reason: str, *,
                resume: bool = False) -> str:
        """Register the run in `active`, write its queued status and start its supervisor. A
        resume carries the earlier leg's status forward (`queued_status`).
        """
        run = ActiveRun(slug=cfg.slug, run_id=f"{cfg.slug}:{ts}", run_ts=ts, run_dir=run_dir,
                        home=self.home_of(cfg), sem=self._sem_for(cfg))
        status_file = run_dir / "status.json"
        prior = read_json(status_file) if resume else None
        atomic_write_json(status_file, active_runs.queued_status(run.run_id, ts, prior))
        self.active[run.home, cfg.slug] = run
        self._spawn_supervisor(run, cfg, reason, resume=resume)
        return run.run_id

    def resume_blocker(self, cfg: RoutineConfig, ts: str) -> str | None:
        """Why `resume` would refuse, in the operator's words, or None when it would proceed.
        `resume` asks this rather than testing for itself, so the two cannot disagree.
        """
        if self.draining:
            return "the daemon is draining for a restart"
        if live := self.active.get((self.home_of(cfg), cfg.slug)):
            return f"another run of {cfg.slug} is already active ({live.run_id})"
        if not (cfg.dir / "runs" / ts).is_dir():
            return f"run directory for {ts} is gone"
        return isolation.refusal(self.server, cfg) or None

    async def resume(self, cfg: RoutineConfig, ts: str, *, reason: str = "resume") -> str | None:
        """Continue an ended run in its own dir, its transcript rehydrated. None when
        `resume_blocker` names a reason it cannot.
        """
        if self.resume_blocker(cfg, ts) is not None:
            return None
        return self._launch(cfg, ts, cfg.dir / "runs" / ts, reason, resume=True)

    async def resume_terminal(self, cfg: RoutineConfig, ts: str | None = None, *,
                              reason: str = "resume") -> str | None:
        """Resume the routine's last run, or the one at `ts`, only if it has ENDED: how a
        finished conversation is woken. None when there is no such run or `resume` refuses.
        """
        runs = registry.run_index(cfg.dir, cfg.slug)
        run = (next((r for r in runs if r.ts == ts), None) if ts
               else (runs[0] if runs else None))
        if run is None or run.state not in registry.TERMINAL_STATES:
            return None
        return await self.resume(cfg, run.ts, reason=reason)

    def spawn(self, coro: Coroutine[None, None, None]) -> asyncio.Task[None]:
        """Run `coro` as a background task and hold it: the loop keeps only a weak reference, and
        a supervisor collected mid-flight would leave its run unsupervised.
        """
        task = asyncio.create_task(coro)
        self._supervisors.add(task)
        task.add_done_callback(self._supervisors.discard)
        return task

    def _spawn_supervisor(self, run: ActiveRun, cfg: RoutineConfig, reason: str,
                          resume: bool = False) -> None:
        self.spawn(self._supervise(run, cfg, reason, resume=resume))

    async def _supervise(self, run: ActiveRun, cfg: RoutineConfig, reason: str,
                         resume: bool = False) -> None:
        """One run from its slot to its reap. Whatever ends it — a skip, a failed launch, an
        abort while queued, a cancel — the slot is returned and the reap runs.
        """
        sem = run.sem or self.semaphore
        stderr = b""
        spawn: asyncio.Task[asyncio.subprocess.Process] | None = None
        try:
            await sem.acquire()
            run.holds_slot = True
            if (not run.cancelled
                    and await admission.admit(run, cfg, self.server, reason, resume)
                    and not run.cancelled and not run.user_cancel):
                spawn = asyncio.create_task(asyncio.create_subprocess_exec(
                    *engine_process.engine_cmd(self.server, str(cfg.dir), run.run_ts,
                                               resume=resume),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                    cwd=str(cfg.dir),
                    env=engine_process.engine_env(),
                ))
                # Shielded: a cancel must not lose a process created before its handle arrives.
                run.proc = await asyncio.shield(spawn)
                if self._launch_cancelled(run):
                    await engine_process.kill_and_reap(run.proc)
                    admission.terminal(run, "aborted", "failed", "Run aborted during launch")
                    return
                stderr = await self._attend(run, run.proc, reason)
        except asyncio.CancelledError:
            run.user_cancel = True
            await runner_reap.finish_despite_cancel(self._end_cancelled(run, spawn))
            raise
        except Exception as exc:
            admission.terminal(run, "failed", "failed", f"Run launch failed: {exc}")
        finally:
            if run.proc is not None:
                await runner_reap.finish_despite_cancel(runner_reap.end_leftovers(run, cfg))
            if run.holds_slot:
                sem.release()
                run.holds_slot = False
            await runner_reap.reap_owning(self, run, cfg, stderr)

    async def _attend(self, run: ActiveRun, proc: asyncio.subprocess.Process,
                      reason: str) -> bytes:
        """Announce the started engine, watch it until it exits, and return its stderr tail."""
        self.bus.publish({"event": "run_started", "routine": run.slug,
                          "run_id": run.run_id, "reason": reason})
        if self.center is not None:
            self.center.open_process(run.run_id, kind="run", label=run.slug, run_id=run.run_id)
        log.info("run_started routine=%s run=%s pid=%s reason=%s",
                 run.slug, run.run_id, proc.pid, reason)
        waiter = asyncio.create_task(self._watch_waiting(run))
        tailer = (asyncio.create_task(
                      tail_llm_sidecar(run.run_dir, self._llm_recorder(run, self.center)))
                  if self.center is not None else None)
        try:
            return await engine_process.wait_keeping_stderr_tail(proc)
        finally:
            waiter.cancel()
            if tailer is not None:
                await self._stop_tailer(tailer, run)

    @staticmethod
    async def _end_cancelled(run: ActiveRun,
                             spawn: asyncio.Task[asyncio.subprocess.Process] | None) -> None:
        """Kill the engine of a run whose supervisor was cancelled, waiting first for a process
        still being created, and close the run out.
        """
        if spawn is not None and run.proc is None:
            with contextlib.suppress(Exception):
                run.proc = await spawn
        if run.proc is not None:
            await engine_process.kill_and_reap(run.proc)
        admission.terminal(run, "aborted", "failed", "Run supervisor cancelled")

    @staticmethod
    async def _stop_tailer(tailer: asyncio.Task, run: ActiveRun) -> None:
        """Stop the run's sidecar tailer; its `finally` drains the records the engine wrote last.
        The tailer only observes, so a failure it died of is logged and never re-raised: it
        would otherwise be taken for a failed launch and overwrite the run's own outcome.
        """
        tailer.cancel()
        try:
            await tailer
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("llm sidecar tailer of %s failed — its LLM calls stopped reaching "
                          "the task center; the run's own outcome stands", run.run_id)

    @staticmethod
    def _launch_cancelled(run: ActiveRun) -> bool:
        """Was the run aborted while its process was being created? A call, so the flags are read
        again after the await.
        """
        return run.cancelled or run.user_cancel

    async def _watch_waiting(self, run: ActiveRun) -> None:
        """Give the slot back while the run is parked on a person, and take one again when it
        works on. The engine never waits for that, so a brief oversubscription is accepted.
        """
        sem = run.sem or self.semaphore
        while True:
            await asyncio.sleep(STATUS_POLL_S)
            st = read_json(run.run_dir / "status.json")
            state = st.get("state") if isinstance(st, dict) else None
            if state in _PARKED_STATES and run.holds_slot:
                run.holds_slot = False
                sem.release()
                self.bus.publish({"event": "run_state", "routine": run.slug,
                                  "run_id": run.run_id, "state": state})
            elif state not in (*_PARKED_STATES, None) and not run.holds_slot:
                await sem.acquire()  # cancellation-safe: waiter is discarded
                run.holds_slot = True
                self.bus.publish({"event": "run_state", "routine": run.slug,
                                  "run_id": run.run_id, "state": state})

    @staticmethod
    def _llm_recorder(run: ActiveRun, center: TaskCenter) -> Callable[[dict], None]:
        """The sidecar tailer's callback: attribute each LLM record to this run and hand it to
        the task center.
        """
        def _on(rec: dict) -> None:
            rec["run_id"] = run.run_id
            rec.setdefault("process_id", run.run_id)   # no engine-call scope: run = process
            center.ingest(rec)
        return _on

    async def abort(self, run_id: str, home: str = "", *, await_grace: bool = True) -> bool:
        """Abort the live run `run_id` names; False when there is none. `home` is the home the
        caller found it in: without it, an id two homes answer to aborts nothing.

        `await_grace=False` answers once the signal is sent, for a caller a person is waiting on.
        """
        run = active_runs.find(self.active, run_id, home)
        if not run:
            return False
        if run.proc is None:
            # Still queued: the supervisor reads the flag once it holds a slot and spawns
            # nothing. The status is closed out here so the run does not read queued till then.
            run.cancelled = True
            raw = read_json(run.run_dir / "status.json")
            st: dict = raw if isinstance(raw, dict) else {"run_id": run.run_id}
            st.update(state="aborted", updated=now_iso(), question=None)
            atomic_write_json(run.run_dir / "status.json", st)
            return True
        # Before the signal: an engine that dies without a finish is closed out as a cancel.
        run.user_cancel = True
        return await engine_process.abort_process(run.proc.pid, await_grace=await_grace)


