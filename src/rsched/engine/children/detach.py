"""The `detach` action handler — launch a long background task that outlives this reply.

`detach` is the CROSS-REPLY counterpart to `child` (within-reply children that die
when the reply's process exits). It does NOT run anything in-process: it drops an intent file in
`background_home/.requests/` and returns immediately. The daemon's DetachedManager picks the
intent up, materializes + fires the task as its own `engine-run` subprocess, and — on completion
— delivers the result back into this conversation (see daemon/background/detached.py). So the engine
side is deliberately tiny; all lifecycle logic lives in the daemon (the single writer of
background_home).

The intent carries the conversation's FOLDER GRANTS for this run (allowed now, never a once-armed
one): its config roots are copied by the daemon from routine.yaml, but a folder the person allowed
mid-conversation lives only in the run's overlay, and a task without it cannot reach the very
files it was detached to work on.

Structural rule: detach is only valid from a ROOT CONVERSATION (depth 0, dir directly under
conversations_home). A scheduled routine has no waiting user to relay the result to, and a
within-reply child (depth > 0) or a detached task itself must not spawn further detaches.
"""

from __future__ import annotations

from rsched.core.ids import background_task_id
from rsched.core.paths import atomic_write_json
from rsched.engine.loop.run_context import RunContext
from rsched.runs.runkind import is_root_conversation


def handle_detach(ctx: RunContext, action: dict) -> dict:
    """Write the detached-task intent (or reject when not a root conversation). Returns the
    observation dict the loop records and renders.
    """
    if not is_root_conversation(ctx):
        return {"kind": "detach", "rejected": True,
                "reason": "detach is only available from a top-level conversation (not a scheduled "
                          "routine, and not a within-reply child). Do the work directly, or use "
                          "a `child` run to decompose it inside this reply."}
    workflow = (action.get("workflow") or "").strip() or "general-task"
    label = (action.get("label") or "").strip() or "background task"
    taskid = background_task_id(ctx.routine.slug)
    reqs = ctx.server.background_home / ".requests"
    reqs.mkdir(parents=True, exist_ok=True)
    atomic_write_json(reqs / f"{taskid}.json",
                      {"taskid": taskid, "prompt": (action.get("prompt") or "").strip(),
                       "workflow": workflow, "label": label,
                       "owner": {"slug": ctx.routine.slug, "dir": str(ctx.routine.dir)},
                       "granted_roots": _granted_roots(ctx)})
    return {"kind": "detach", "taskid": taskid, "label": label, "workflow": workflow}


def _granted_roots(ctx: RunContext) -> dict[str, list[str]]:
    """The run's allowed-now folder grants by config key; a once-armed grant is one action's,
    never a background task's whole run.
    """
    return {key: sorted(e.partition(":")[2] for e in ctx.granted_now
                        if e.startswith(f"{cls}:") and e not in ctx.granted_once)
            for key, cls in (("fs_read_roots", "fs-read"), ("fs_write_roots", "fs-write"))}
