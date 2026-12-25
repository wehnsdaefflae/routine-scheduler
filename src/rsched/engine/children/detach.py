"""The `detach` action — a background task that outlives this reply.

The cross-reply counterpart of `child`. Nothing runs here: an intent file is dropped in
`background_home/.requests/`, and the daemon (`daemon/background/detached.py`, the single writer
of `background_home`) fires the task as its own process and delivers the result back into this
conversation. Only a ROOT CONVERSATION may detach: a scheduled routine has no waiting user to
relay a result to, and a child or a detached task must not spawn further detaches.
"""

from __future__ import annotations

from rsched.core.ids import background_task_id
from rsched.core.paths import atomic_write_json
from rsched.engine.loop.run_context import RunContext
from rsched.runs.runkind import is_root_conversation

from .build import DEFAULT_WORKFLOW


def handle_detach(ctx: RunContext, action: dict) -> dict:
    """Write the detached-task intent (or reject when not a root conversation). Returns the
    observation dict the loop records and renders.
    """
    if not is_root_conversation(ctx):
        return {"kind": "detach", "rejected": True,
                "reason": "detach is only available from a top-level conversation (not a scheduled "
                          "routine, and not a within-reply child). Do the work directly, or use "
                          "a `child` run to decompose it inside this reply."}
    workflow = (action.get("workflow") or "").strip() or DEFAULT_WORKFLOW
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
    """The run's allowed-now folder grants by config key, for the task's own roots: a folder
    allowed mid-conversation lives only in the run's overlay, where the daemon cannot read it.
    A once-armed grant is one action's, never a background task's whole run.
    """
    return {key: sorted(e.partition(":")[2] for e in ctx.granted_now
                        if e.startswith(f"{cls}:") and e not in ctx.granted_once)
            for key, cls in (("fs_read_roots", "fs-read"), ("fs_write_roots", "fs-write"))}
