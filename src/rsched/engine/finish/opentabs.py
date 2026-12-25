"""The finish gate's rung for a browser tab this run opened and never closed.

The shared browser is one process for the whole fleet with a hard memory limit, and nothing in
the engine closes a tab: a run that forgets leaks it for the container's lifetime. The signal is
the session HANDLE the browser util writes beside the run (`state/browser-session*.json`, one
per `--name`) and deletes on every stop path, so a handle still on disk means `stop` never ran.
Asked at most once per guard scope (`loop._tabs_asked`), so an unreachable browser can never
trap a run.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rsched.engine.loop.run_context import RunContext, work_dir

#: The rung's key — the one the deferral records and `frictions` counts it under.
KEY = "open_tabs"

#: Where the browser util keeps its session handles, relative to the run's working directory.
HANDLE_GLOB = "state/browser-session*.json"


def configure(loop: Any) -> None:
    """This layer's run state: the rung's once-budget, built empty."""
    loop._tabs_asked = False


def rebuild(loop: Any, events: list[dict]) -> None:
    """Re-seed the once-budget from this leg's scope, so a resume does not ask twice."""
    loop._tabs_asked = any(
        (ev.get("payload") or {}).get(KEY)
        for ev in events
        if ev.get("type") == "observation" and (ev.get("payload") or {}).get("kind") == "finish"
    )


def _run_started(ctx: RunContext) -> float:
    """The run's start as a POSIX timestamp — the floor a handle's own `started` is read
    against. A resumed leg keeps the original stamp, so the whole run answers for its tabs.
    """
    try:
        return datetime.strptime(ctx.run_ts, "%Y%m%d-%H%M%S").replace(tzinfo=UTC).timestamp()
    except (AttributeError, TypeError, ValueError):
        return 0.0


def open_sessions(ctx: RunContext) -> list[str]:
    """The session names this run attached and has not stopped, in a stable order.

    Two handle fields make it exact. `started` is compared against the RUN's own start, so a
    stale handle an earlier run left behind is not this run's to answer for. `owned_tab` is
    the tab the session CREATED: a handle without it adopted a person's tab, and closing that
    would destroy a tab this run did not make. Anything unreadable yields NO session, so a
    broken handle costs a reminder rather than a run's finish.
    """
    floor = _run_started(ctx)
    found: list[str] = []
    try:
        handles = sorted(Path(work_dir(ctx)).glob(HANDLE_GLOB))
    except (OSError, TypeError):
        return []
    for handle in handles:
        try:
            sess = json.loads(handle.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if not isinstance(sess, dict) or not sess.get("owned_tab"):
            continue        # adopted, or written without the field: not this run's to close
        try:
            started = float(sess.get("started") or 0.0)
        except (TypeError, ValueError):
            continue
        if started >= floor:
            found.append(str(sess.get("name") or "default"))
    return found


def deferral(names: list[str]) -> str:
    """What the model reads when the rung fires: the sessions, and the one call that settles it."""
    which = ", ".join(f"`{n}`" for n in names)
    plural = "tabs" if len(names) > 1 else "a tab"
    return ("OBSERVATION (finish deferred): this run still holds " + plural + " in the shared "
            f"browser — session(s) {which}. That browser is one process for the whole fleet with "
            "a hard memory limit, and nothing closes a tab afterwards, so a forgotten tab stays "
            "open for every other routine. Stop each session (`browser-session stop --name "
            "<session>`; add `--keep-tab` only for a tab deliberately left open for a person to "
            "finish in), then finish again.")


def unclosed(loop: Any, ctx: RunContext) -> tuple[str, dict[str, Any]] | None:
    """`(deferral, keys)` for a finish that leaves this run's own browser tabs open, else None."""
    if getattr(loop, "_tabs_asked", False):
        return None
    names = open_sessions(ctx)
    if not names:
        return None
    loop._tabs_asked = True
    return deferral(names), {KEY: names}
