"""The LLM task center: which model calls are in flight or just finished, for the console's overlay.

In-process calls arrive through `DaemonSink`, an engine's through `llm_tailer`; `ingest` folds both
and publishes each as an `llm_task` event. A process is what groups calls: a run, or a multi-call
action of the console. Everything mutates on the daemon's event loop, so there is no lock.
"""

from __future__ import annotations

import asyncio
import time

from rsched.core.ids import now_iso

from .events import EventBus

#: How long a finished call or closed process stays listed, so its end is seen.
LINGER_S = 12.0

#: The cap on listed calls; past it the oldest finished ones go first.
MAX_TASKS = 1000

#: When an unfinished call counts as abandoned. The backstop for a caller that never reports back:
#: well above the slowest real call, so it never takes live work.
MAX_RUNNING_S = 3600.0

#: A lifecycle record's `phase` as the status shown for its call.
_STATUS = {"started": "running", "attempt": "retrying", "finished": "done", "failed": "error"}

#: Every status of a call that has not ended — the one tuple each check reads, since a status one of
#: them missed would keep its call listed for the daemon's lifetime.
IN_FLIGHT = ("running", "retrying")

#: Monotonic bookkeeping, meaningless to a client.
_TASK_CLOCKS = ("done_at", "started_at")


class TaskCenter:
    """The daemon's one registry of open processes and of live and just-finished calls."""

    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self.processes: dict[str, dict] = {}
        self.tasks: dict[str, dict] = {}

    def open_process(self, id: str, *, kind: str, label: str, run_id: str | None = None) -> None:
        """List a process, under which calls carrying its id as `process_id` are grouped."""
        self.processes[id] = {"id": id, "kind": kind, "label": label, "run_id": run_id,
                              "opened": now_iso(), "closed": False}
        self.bus.publish({"event": "llm_process", "phase": "opened", "id": id,
                          "kind": kind, "label": label, "run_id": run_id})

    def close_process(self, id: str, *, error: str | None = None) -> None:
        """End a process and every call of it still in flight: whatever ran them is gone, possibly
        killed mid-call, so no record of their end will come.
        """
        process = self.processes.get(id)
        if process is None:
            return
        now = time.monotonic()
        process.update(closed=True, closed_at=now)
        if error:
            process["error"] = error
        for task in self.tasks.values():
            if task.get("process_id") == id and task["status"] in IN_FLIGHT:
                _fail(task, "ended before completion", now)
        self._prune()
        self.bus.publish({"event": "llm_process", "phase": "closed", "id": id, "error": error})

    def ingest(self, rec: dict) -> None:
        """Fold one lifecycle record into its call and broadcast it. A record without an id is
        ignored.
        """
        tid = rec.get("id")
        if not tid:
            return
        now = time.monotonic()
        task = self.tasks.setdefault(tid, {"started_at": now, "status": "running"})
        task.update(rec)
        task["status"] = _STATUS.get(str(rec.get("phase") or ""), task["status"])
        if task["status"] not in IN_FLIGHT:
            task["done_at"] = now
        self._prune()
        self.bus.publish({"event": "llm_task", "status": task["status"], **rec})

    def snapshot(self) -> dict:
        """What is listed now — what a client reconciles its live view against."""
        self._prune()
        return {"processes": [_without(p, ("closed_at",)) for p in self.processes.values()],
                "tasks": [_without(t, _TASK_CLOCKS) for t in self.tasks.values()]}

    def _prune(self) -> None:
        now = time.monotonic()
        self._end_abandoned(now)
        for tid in [tid for tid, task in self.tasks.items()
                    if "done_at" in task and now - task["done_at"] > LINGER_S]:
            del self.tasks[tid]
        self._enforce_cap()
        busy = {task.get("process_id") for task in self.tasks.values()
                if task["status"] in IN_FLIGHT}
        for pid in [pid for pid, process in self.processes.items()
                    if process["closed"] and pid not in busy
                    and now - process["closed_at"] > LINGER_S]:
            del self.processes[pid]

    def _end_abandoned(self, now: float) -> None:
        """Fail each call in flight past `MAX_RUNNING_S`; it then lingers like any other, so the
        console can show why it went.
        """
        for task in self.tasks.values():
            if task["status"] in IN_FLIGHT and now - task["started_at"] > MAX_RUNNING_S:
                _fail(task, f"abandoned: no result after {int(MAX_RUNNING_S)}s", now)

    def _enforce_cap(self) -> None:
        excess = len(self.tasks) - MAX_TASKS
        if excess > 0:
            finished = sorted((task["done_at"], tid) for tid, task in self.tasks.items()
                              if "done_at" in task)
            for _, tid in finished[:excess]:
                del self.tasks[tid]


def _fail(task: dict, why: str, now: float) -> None:
    """End a call nothing will report on any more, keeping an error it already carries."""
    task.update(status="error", error=task.get("error") or why, done_at=now)


def _without(entry: dict, keys: tuple[str, ...]) -> dict:
    return {k: v for k, v in entry.items() if k not in keys}


class DaemonSink:
    """This process's own sink. A call runs in a worker thread, so each record is marshalled onto
    the event loop, where the center lives.
    """

    def __init__(self, center: TaskCenter, loop: asyncio.AbstractEventLoop) -> None:
        self.center = center
        self.loop = loop

    def record(self, rec: dict) -> None:
        """Take one lifecycle record, from any thread."""
        self.loop.call_soon_threadsafe(self.center.ingest, rec)
