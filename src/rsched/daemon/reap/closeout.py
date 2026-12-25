"""Writing a dead run's ending: the synthetic finish, the terminal status, the result.md and the
health event its engine is no longer there to write.

One write sequence with two entry points. `close_out` is SYNCHRONOUS, because the boot reap calls
it with no event loop to hand work to; `aclose_out` performs the same call on a worker thread,
because the live reap runs on the loop and these writes fsync.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl, atomic_write, atomic_write_json, read_json
from rsched.health.log import log_health_event
from rsched.runs.deathcause import classify_cause


def close_out(routines_home: Path, run_dir: Path, run_id: str, message: str, *,
              user_cancel: bool = False, rc: int | None = None, vm_hwm_kb: int | None = None,
              status: str = "failed", cause: str | None = None) -> None:
    """Close out a run whose engine is gone, which makes this the only writer left in its dir.

    `status` is the terminal state to record: `aborted` for a run the daemon's own exit killed,
    since nothing about the routine failed. `user_cancel` files the death as `run_canceled`
    instead of `orphaned_run`. `rc` and `vm_hwm_kb` ride the health event as fields, so "was this
    a signal kill?" needs no parsing. `cause` is derived from those facts unless the caller, like
    the boot reap, has evidence of its own.
    """
    # Bound beside the `log_health_event` call: the vocabulary check resolves an event name from
    # the literals bound in the file that files it.
    event = "run_canceled" if user_cancel else "orphaned_run"
    if cause is None:
        cause = classify_cause(rc, user_cancel=user_cancel, vm_hwm_kb=vm_hwm_kb)
    try:
        append_jsonl(run_dir / "transcript.jsonl",
                     {"ts": now_iso(), "type": "finish",
                      "payload": {"status": status, "summary": message, "authored": False}})
    except OSError:
        pass   # the terminal status below matters more than the transcript's last row
    raw = read_json(run_dir / "status.json")
    st: dict = raw if isinstance(raw, dict) else {"run_id": run_id}
    st.update(state=status, updated=now_iso(), question=None)
    atomic_write_json(run_dir / "status.json", st)
    atomic_write(run_dir / "result.md", message + "\n")
    log_health_event(routines_home, event, routine=run_id.split(":", maxsplit=1)[0],
                     run_id=run_id, detail=message[:500], rc=rc, vm_hwm_kb=vm_hwm_kb, cause=cause)


async def aclose_out(routines_home: Path, run_dir: Path, run_id: str, message: str,
                     **facts) -> None:
    """`close_out`, with its keyword `facts`, off the event loop."""
    await asyncio.to_thread(close_out, routines_home, run_dir, run_id, message, **facts)
