"""Writing a dead run's ending — the close-out, and the one place that performs its writes.

Extracted from `runner_reap.py`, which owns everything that happens once a process stops, the
same way `deathcause.py` and `reap_resume.py` were. The reason this is its own file is the
reason the split happened at all: the LIVE reap must perform these writes off the event loop
while the BOOT reap, which has no loop, performs them inline — one write sequence, two entry
points, and nothing else in the reap cares how they are reached.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl, atomic_write, atomic_write_json, read_json
from rsched.health.health_events import log_health_event
from rsched.runs.deathcause import classify_cause


def close_out(runner, run_dir: Path, run_id: str, message: str, *,
              event: str | None = None, user_cancel: bool = False,
              rc: int | None = None,
              vm_hwm_kb: int | None = None, status: str = "failed",
              cause: str | None = None) -> None:
    """Append a synthetic finish to a dead run (single writer: the engine is gone).
    The health-stream entry is `orphaned_run` for a crash or a dead pid and `run_canceled`
    when the death was a user-requested abort (F188) — same payload shape — so a caller
    passes the FACT (`user_cancel`) and this module names the event. `event` still overrides
    it outright, for a caller that knows the name it wants.

    `rc` and `vm_hwm_kb` ride along as STRUCTURED health fields when the reap knows them
    (F422): the two events differ by who asked for the death, not by how the process died,
    so "was this a signal kill?" is only answerable from the exit status. An orphan
    recovered at boot has no process left to report on and passes neither.

    `cause` names WHY the process is gone and is the field F480 exists for. Left unset it is
    derived from `rc` by `classify_cause`, which is right for every live-reap caller; the boot
    reap passes it explicitly because it has no rc and must not let a derived default speak
    for evidence it does not have.

    `status` is the TERMINAL STATE to record, and it is not always `failed` (R1512/R1514).
    A run the daemon itself killed by restarting did not fail — nothing about the routine or
    its recipe went wrong — but it was written as `failed` at turn 0, so five routines showed
    a failure they did not cause and a sweep had to open each result.md to tell an
    infrastructure event from a broken recipe. `aborted` already means "ended because
    something outside the run said stop" everywhere else (registry.TERMINAL_STATES, the health
    read model, the CLI exit map), so the honest close-out reuses it rather than inventing a
    sixth state.

    SYNCHRONOUS, and it must stay so: the boot reap runs before any event loop exists.
    """
    _write(runner, run_dir, run_id, message, event=event, user_cancel=user_cancel,
           rc=rc, vm_hwm_kb=vm_hwm_kb, status=status, cause=cause)


async def aclose_out(runner, run_dir: Path, run_id: str, message: str, **kw) -> None:
    """`close_out` performed OFF the event loop — what the LIVE reap calls.

    The reap runs inside the supervisor task, on the loop thread, and the close-out appends to
    a transcript, rewrites `status.json`, writes `result.md` and appends a health event: four
    `fsync`ing writes that every SSE stream, API request and scheduler tick would wait on. The
    loop should perform none of them, whatever they measure on local disk — on a routines home
    that is not local disk they are the whole stall. `prune_runs` moved retention off the loop
    for the same reason.

    Both entry points reach the same bytes in the same order, so there is one write sequence
    to reason about and not two.
    """
    await asyncio.to_thread(close_out, runner, run_dir, run_id, message, **kw)


def _write(runner, run_dir: Path, run_id: str, message: str, *,
           event: str | None, user_cancel: bool, rc: int | None, vm_hwm_kb: int | None,
           status: str, cause: str | None) -> None:
    """Every write a close-out makes, in order: the synthetic finish, the status rewrite, the
    result.md and the health event. Named apart from `close_out` so the whole sequence can be
    handed to a thread in ONE call rather than four.

    """
    # The two endings differ by WHO asked for the death, not by how the process died. Both
    # names are bound HERE, beside the `log_health_event` call, because that is where the
    # vocabulary check resolves an event argument from (`tests/test_health_events.py` reads
    # the literals bound in the same file as the call).
    if event is None:
        event = "run_canceled" if user_cancel else "orphaned_run"
    try:
        append_jsonl(run_dir / "transcript.jsonl",
                     {"ts": now_iso(), "type": "finish",
                      "payload": {"status": status, "summary": message, "authored": False}})
    except OSError:
        pass
    raw = read_json(run_dir / "status.json")
    st: dict = raw if isinstance(raw, dict) else {"run_id": run_id}
    st.update(state=status, updated=now_iso(), question=None)
    atomic_write_json(run_dir / "status.json", st)
    atomic_write(run_dir / "result.md", message + "\n")
    log_health_event(runner.server.routines_home, event,
                     routine=run_id.split(":", maxsplit=1)[0] if ":" in run_id else run_id,
                     run_id=run_id, detail=message[:500], rc=rc, vm_hwm_kb=vm_hwm_kb,
                     cause=cause if cause is not None else classify_cause(rc))
