"""The run's lease on the virtual machine: held from before the first turn until after the outcome
script, given back while the run waits for a person or is paused.

A routine that works in the machine does not run without it. One that only has a screen there runs
on, and a command that needs the screen says why it has none.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.sandbox import sandbox
from rsched.sandbox.machine.lease import RunLease
from rsched.sandbox.machine.place import place_of
from rsched.sandbox.refusal import SandboxRefusal
from rsched.sandbox.sealtable import RECIPE_ENTITY

if TYPE_CHECKING:
    from .run_context import RunContext

log = logging.getLogger("rsched.engine.loop.machinelease")


@contextlib.contextmanager
def held(ctx: RunContext, stopping: Callable[[], bool]) -> Iterator[None]:
    """Settle the root run's place in the machine and hold its lease; `stopping` ends a wait for the
    machine. Raises RuntimeError with the
    reason when the routine works in the machine and it cannot be had.
    """
    place = place_of(ctx.server, ctx.routine)
    screen = place.may_screen       # the place reads the permission; one source for both
    if not (place.whole or screen):
        ctx.place = place
        yield
        return
    lease = RunLease(
        place.user, ctx.run_id, screen=screen, aborted=stopping,
        tree=lambda: sandbox.run_tree(_lasting(ctx), ctx.server.libraries_home))
    ctx.place = replace(place, lease=lease)
    try:
        try:
            lease.id()
        except SandboxRefusal as exc:
            if place.whole:
                raise RuntimeError(f"{ctx.routine.slug} is set to run in the virtual machine "
                                   f"(`isolation: vm`) and did not start: {exc}") from None
            log.warning("run %s has no screen: %s", ctx.run_id, exc)
        yield
    finally:
        lease.close()


def _lasting(ctx: RunContext) -> sandbox.SandboxPolicy:
    """The run's policy without what was allowed for ONE action: the lease outlives that action, and
    what it names stays in view, on the run's screen too. The command that receives such a grant
    names what it opens itself.
    """
    policy = sandbox.policy_for_ctx(ctx)
    once = ctx.granted_once
    folders = {Path(e.partition(":")[2]) for e in once if e.startswith(("fs-read:", "fs-write:"))}
    depth = policy.run_depth
    if depth is not None and any(e.startswith("runs:") for e in once):
        depth = replace(depth, depth="none")
    return replace(policy, read_roots=tuple(r for r in policy.read_roots if r not in folders),
                   write_roots=tuple(r for r in policy.write_roots if r not in folders),
                   recipe_unlocked=policy.recipe_unlocked and RECIPE_ENTITY not in once,
                   run_depth=depth)


def given_back(ctx: RunContext) -> AbstractContextManager[None]:
    """Entered while the run waits: the lease is given back once no command of it is in flight."""
    lease = None if ctx.place is None else ctx.place.lease
    return lease.waiting() if isinstance(lease, RunLease) else contextlib.nullcontext()
