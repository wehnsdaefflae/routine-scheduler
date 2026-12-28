"""The watch over a live run from OUTSIDE it: one that has stopped moving is ended.

The engine checks its own limits between two steps, so an engine held INSIDE a step — a folder on
a network share that never answers — checks nothing, and its lane waits behind it. The daemon
therefore reads whether a run still writes. Every step does: each action, observation and model
call is a line in a file of the run's tree. A run that has written nothing for longer than the step
it is in may take is ended, with the cause `stalled`.

Quiet is measured on the daemon's monotonic clock from when it first saw the newest write, so a
host that slept or a clock that was set moves nobody closer to an end. A run that waits for a
person, or that one paused, is never quiet.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING

from rsched.core.paths import jsonl_records
from rsched.daemon import active_runs, engine_process
from rsched.engine.actions.limits import LIMITS
from rsched.health.log import log_health_event

from .cadence import Interval

if TYPE_CHECKING:   # the runner owns the runs
    from rsched.daemon.runner import Runner

log = logging.getLogger("rsched.daemon")

CHECK_EVERY_S = 30.0

#: What a step with a limit of its own may take ON TOP of it: a call is prepared before its clock
#: starts and wound up after it.
GRACE_S = 15 * 60

#: What a step without a limit may take: a model call with its retries, a large delete.
NO_LIMIT_S = 60 * 60

#: The states in which a run is at work. Queued has no engine; the others wait for a person.
_WORKING = ("starting", "running")

#: The files of a run directory that every step writes to.
_PULSE = ("transcript.jsonl", "llm-tasks.jsonl", "status.json")

#: How much of a transcript's end is read for the step it is in.
_TAIL_BYTES = 256 * 1024


class StuckWatch:
    """The daemon's look at every live run. `_seen` holds, by run id and home, the newest write
    and the moment the daemon first saw it.
    """

    def __init__(self, runner: Runner) -> None:
        self.runner = runner
        self._due = Interval(CHECK_EVERY_S)
        self._seen: dict[tuple[str, str], tuple[int, float]] = {}

    async def tick(self) -> None:
        """The scheduler's entry: a look once every CHECK_EVERY_S."""
        if self._due.take():
            await self.check()

    async def check(self) -> None:
        """Look at every live run and end the stuck ones, one failure never hiding the next run."""
        runs = {(run.home, run.run_id): run for run in list(self.runner.active.values())}
        self._seen = {key: seen for key, seen in self._seen.items() if key in runs}
        for key, run in runs.items():
            if run.proc is None or run.stalled or run.user_cancel:
                continue
            try:
                why = await asyncio.to_thread(self._stalled, key, run)
                if why and run.proc.returncode is None and not run.user_cancel:
                    await self._end(run, why)
            except Exception:
                log.exception("stuck watch: %s could not be looked at", run.run_id)

    def _stalled(self, key: tuple[str, str], run: active_runs.ActiveRun) -> str:
        """Why this run counts as stuck, or ""."""
        now = monotonic()
        newest = max(_writes(run.run_dir), default=0)
        seen = self._seen.get(key)
        if seen is None or seen[0] != newest or active_runs.run_state(run) not in _WORKING:
            self._seen[key] = (newest, now)
            return ""
        quiet = now - seen[1]
        step, allowed = _step(run.run_dir / "transcript.jsonl")
        if quiet < allowed:
            return ""
        return (f"the run wrote nothing for {int(quiet // 60)} minutes in {step}, which may take "
                f"{int(allowed // 60)} at most; the scheduler ended it, because a run held inside "
                "a step cannot end itself")

    async def _end(self, run: active_runs.ActiveRun, why: str) -> None:
        run.stalled = why      # before the signal: the reap reads it for the run's ending
        log.warning("stuck watch: ending %s — %s", run.run_id, why)
        await asyncio.to_thread(self._file, run, why)
        if run.proc is not None:
            await engine_process.abort_process(run.proc.pid)

    def _file(self, run: active_runs.ActiveRun, why: str) -> None:
        log_health_event(self.runner.server.routines_home, "run_stalled", routine=run.slug,
                         run_id=run.run_id, detail=why)


def _writes(run_dir: Path) -> Iterator[int]:
    """When each pulse file of this run and of its child runs was last written."""
    for name in _PULSE:
        try:
            yield (run_dir / name).stat().st_mtime_ns
        except OSError:
            continue
    for child in (run_dir / "sub").glob("*/"):
        yield from _writes(child)


def _step(transcript: Path) -> tuple[str, float]:
    """The step the run is in, in words, and the seconds it may be quiet."""
    try:
        with transcript.open("rb") as stream:
            stream.seek(max(0, transcript.stat().st_size - _TAIL_BYTES))
            tail = stream.read().decode("utf-8", "replace")
    except OSError:
        tail = ""
    last: dict = next((e for e in reversed(jsonl_records(tail))
                 if e.get("type") in ("assistant_action", "observation")), {})
    action = last.get("payload")
    if last.get("type") != "assistant_action" or not isinstance(action, dict):
        return "a step without a limit of its own", NO_LIMIT_S
    kind = str(action.get("kind"))
    limit = action.get("timeout_s") or LIMITS.get(kind)
    if kind not in LIMITS or not isinstance(limit, int):
        return f"a `{kind}` step", NO_LIMIT_S
    return f"a `{kind}` step with a limit of {limit} seconds", limit + GRACE_S
