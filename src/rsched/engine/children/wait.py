"""The `wait` action — block until a child run exits or a backgrounded call lands.

What each mode waits for: `n`, that child alone; `all`, every child and every backgrounded call;
neither, the next unreported child exit or landing. Each returns at once when that has already
happened, and the last also when nothing is in flight any longer, since no event can come.

A landed call is only NAMED here: its observation is delivered at the next turn boundary, the
one delivery path. Landings are noticed by the poll of the child-exit event, never by a second
wake channel.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from rsched.messages import channels, inbox

from . import orphans

if TYPE_CHECKING:
    from .subruns import SubrunManager

#: How long a `wait` blocks when the action names no `timeout_s`; the console reads it through
#: `engine/actions/actionlimits.py`.
WAIT_DEFAULT_TIMEOUT_S = 600


def wait(subs: SubrunManager, action: dict, *, poll_s: float,
         aborted: Callable[[], bool]) -> dict:
    """Block per the module docstring; the observation names what finished and what runs on."""
    ctx, background = subs.parent.ctx, subs.parent.background
    n = action.get("n")
    want_all = bool(action.get("all"))
    deadline = time.monotonic() + float(action.get("timeout_s") or WAIT_DEFAULT_TIMEOUT_S)
    if n is not None and int(n) not in subs.subruns:
        return {"kind": "wait", "error": orphans.no_such_child(ctx.run_dir, int(n))}
    if n is None and not subs.subruns and not background.pending:
        return {"kind": "wait", "error": "nothing to wait for: no child runs have been spawned "
                                         "and no background call is in flight"}

    def bg_landed() -> list[str]:
        return [p.handle for p in background.pending if p.done]

    def bg_running() -> list[str]:
        return [p.handle for p in background.pending if not p.done]

    def satisfied() -> bool:
        children = subs.subruns.values()
        if n is not None:
            return subs.subruns[int(n)].done.is_set()
        if want_all:
            return all(s.done.is_set() for s in children) and not bg_running()
        return (any(s.done.is_set() and not s.announced for s in children) or bool(bg_landed())
                or (all(s.done.is_set() for s in children) and not bg_running()))

    def still_running() -> list[int]:
        return [s.n for s in subs.subruns.values() if not s.done.is_set()]

    def answer(**extra) -> dict:
        out = {"kind": "wait", **extra, "finished": subs.finished_rows(
            subs.take_finished_unannounced()), "still_running": still_running()}
        if landed := bg_landed():
            out["background_landed"] = landed
        if running := bg_running():
            out["background_running"] = running
        return out

    while time.monotonic() < deadline:
        if aborted():
            break
        # A user message must not starve behind a wait: yield to the turn loop, which drains it
        # — what is in flight runs on. Root runs only: a child does not drain the routine inbox.
        if (ctx.depth == 0
                and inbox.has_pending_messages(ctx.routine.dir,
                                               vias=channels.LIVE_MESSAGE_VIAS)):
            return answer(interrupted_by_user=True, timed_out=False)
        subs.exit_event.clear()
        # re-check after clear: an exit between check and wait must not be lost
        if satisfied():
            break
        subs.exit_event.wait(timeout=min(poll_s, max(0.0, deadline - time.monotonic())))
    return answer(timed_out=not satisfied())  # before collection flips `announced`
