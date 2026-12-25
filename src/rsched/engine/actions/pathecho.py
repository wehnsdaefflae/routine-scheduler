"""WHERE a relative path actually landed, when that was not the working directory.

A file action's relative `path` is looked for in the run's granted roots in order — the first
root that already holds it, else the first holding its parent, else the working directory — so
it may resolve somewhere the relative string does not show. A util is launched with the working
directory as its cwd, so handed the same relative path it reports the file missing. Every file
action therefore says where the path went whenever that is not under the working directory: one
annotation at the dispatch funnel, since the actions do not differ in this.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rsched.engine.loop import run_context

#: The file actions whose `path` goes through `resolve_action_path`. `move` carries `src`/`dst`
#: instead and is annotated through them; an action absent here is never touched.
PATH_ACTIONS = ("read_file", "write_file", "edit_file", "delete", "mkdir")

#: What the run is told. It names the directory the path was taken to be relative to, because
#: that is the thing the caller had wrong — not the path, which was exactly as written.
ELSEWHERE_NOTE = ("this RELATIVE path resolved in a granted root rather than in your working "
                  "directory, because that root already holds it (or its parent) — a util is "
                  "launched with your working directory as its cwd, so hand it THIS absolute "
                  "path, not the relative one")


def _resolved(ctx: Any, rel: object, *, write: bool) -> Path | None:
    """Where `rel` resolved, or None when it is not a relative path this can speak about.

    FAILS OPEN on anything the context cannot answer: this runs on every routed action, and
    callers hand in context stand-ins carrying only what their own subject needs. An annotation
    is a diagnostic, and a diagnostic may never be the reason a working action fails.
    """
    if not isinstance(rel, str) or not rel or Path(rel).is_absolute():
        return None
    try:
        return run_context.resolve_action_path(ctx, rel, write=write)
    except Exception:
        return None


def _elsewhere(ctx: Any, rel: object, *, write: bool) -> str:
    """The absolute path `rel` landed on when that is OUTSIDE the working directory, else "".

    Resolved on BOTH sides (`work_dir` too): the working directory reached through a symlink
    would otherwise read as a different place and annotate every single action. Fails open for
    the same reason as `_resolved`.
    """
    resolved = _resolved(ctx, rel, write=write)
    if resolved is None:
        return ""
    try:
        work = Path(run_context.work_dir(ctx)).resolve()
    except Exception:
        return ""
    return "" if resolved.is_relative_to(work) else str(resolved)


def annotate(action: dict, obs: dict, ctx: Any) -> dict:
    """Add `resolved_path` (and `resolved_src` / `resolved_dst` for a move) to `obs` when a
    relative path landed outside the working directory. Returns the same dict.

    Total by construction: the only thing here that can fail is the context, and that fail-open
    lives in `_resolved`.
    """
    kind = str(action.get("kind") or "")
    write = kind != "read_file"
    if kind in PATH_ACTIONS:
        asked = action.get("paths")
        for rel in (asked if isinstance(asked, list) else [action.get("path")]):
            if where := _elsewhere(ctx, rel, write=write):
                obs["resolved_path"] = where
                obs["resolved_note"] = ELSEWHERE_NOTE
                break
    elif kind == "move":
        for field, key in (("src", "resolved_src"), ("dst", "resolved_dst")):
            if where := _elsewhere(ctx, action.get(field), write=True):
                obs[key] = where
                obs["resolved_note"] = ELSEWHERE_NOTE
    return obs
