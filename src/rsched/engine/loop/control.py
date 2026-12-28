"""The signals a live run obeys: abort the run, pause it, cancel one call.

A LEAF: everything a blocking wait in the engine needs to notice it should stop, importable from
any engine module without a cycle. control.json stays web-owned — the engine only reads it. The
abort flag and `cancel_action` are also read MID-turn by a command in flight
(`RunContext.aborted`, `cancelled_for_turn`); the pause is read only between turns.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from rsched.core.paths import read_json
from rsched.runs import abortmark
from rsched.scheduling.pause import generation

from . import machinelease

#: How often a blocking wait in the engine wakes to look around, in seconds.
POLL_S = 2.0

_ABORT = {"flag": False}


def request_abort() -> None:
    """Raise the process-wide abort: read at turn boundaries by every loop in the process and,
    while a jailed command runs, by `process.run_jailed`.
    """
    _ABORT["flag"] = True


def abort_requested() -> bool:
    """Whether the process-wide abort has been raised."""
    return _ABORT["flag"]


def signalled(actor: str, reason: str) -> None:
    """A signal handler's door: record WHO this signal is, then raise the process-wide flag —
    in that order, because the flag ends the run and the record is its only witness
    (`runs/abortmark.py`).
    """
    abortmark.record_signal(actor, reason)
    request_abort()


class RunAborted(Exception):  # noqa: N818 — control-flow signal (caught to finish as aborted)
    """Raised at a turn boundary when an abort was requested — the process-wide flag or a
    parent's kill of this child — and caught by the loop to finish the run as `aborted`.
    """


def pause_gate(loop, poll_s: float) -> None:
    """Hold the run while control.json says pause; the waiting time is credited back to
    the wall-clock budget.
    """
    ctx = loop.ctx
    control = ctx.root_run_dir / "control.json"

    def held() -> bool:
        obj = read_json(control)
        return isinstance(obj, dict) and bool(
            obj.get("pause") or (obj.get("scheduling_pause")
                                 and obj["scheduling_pause"] == generation(ctx.server)))

    if not held():
        return
    ctx.write_status("paused")
    started = time.monotonic()
    try:
        # a pause stops the whole tree of children, so any of them may give the machine back
        with machinelease.given_back(ctx):
            while True:
                if loop._aborted():
                    raise RunAborted
                time.sleep(poll_s)
                if not held():
                    break
    finally:
        # an abort mid-pause credits the waited time too — paused waiting must never be
        # booked as active wall-clock in the final status
        ctx.credit_suspended(time.monotonic() - started)
    ctx.write_status("running")


def cancelled_for_turn(ctx) -> Callable[[], bool]:
    """The per-call cancel check a jailed command polls: control.json's `cancel_action` names
    the TURN whose call the operator stopped, and this returns True only while that turn is
    the one running.

    KEYED BY TURN, and that is the whole safety property: a bare flag would be read by whatever
    call is in flight next — possibly one the operator never asked to stop. "Stop the call of
    turn N" expires by itself.

    A POLLED FILE READ (like `pause_gate`), because the engine is blocked inside `run_jailed`'s
    wait with no signal or turn boundary to read it at. A missing or malformed file, or a value
    that is not a plain int (BOOLS INCLUDED — `True == 1`), reads as "not cancelled": a command
    must never be killed by a parse error. A context with no run dir never cancels.
    """
    # A BACKGROUND call carries its own stop predicate, keyed by its handle: it outlives the
    # turn that started it, so a turn key could never fire again. Asked of the background proxy
    # and of contexts no loop drives, hence the probes.
    if (stop := getattr(ctx, "background_stop", None)) is not None:
        return stop
    run_dir = getattr(ctx, "root_run_dir", None)
    turn = getattr(ctx, "turn", 0)
    if run_dir is None:
        return lambda: False
    control = run_dir / "control.json"

    def cancelled() -> bool:
        wanted = read_json(control)
        if not isinstance(wanted, dict):
            return False
        value = wanted.get("cancel_action")
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        return value == turn

    return cancelled
