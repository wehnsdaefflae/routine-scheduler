"""The finish gate's rung for a browser tab this run opened and never closed.

The shared browser is one process for the whole fleet with a hard memory limit, and NOTHING in
the engine ever closes a tab: a run that forgets leaks it for the container's lifetime, and each
renderer costs hundreds of megabytes. The conduct order already exists in the browser-session
permission ("work in a tab of your own and stop it before you finish"); this is its enforcement.

The signal is the session HANDLE the browser util writes beside the run (`state/browser-session*.
json`, one per `--name`), because the util deletes it on EVERY stop path — a released handover
(`--keep-tab`) included. So a handle still on disk means `stop` never ran at all. Two fields make
it exact:

- `started` — when the session attached. Compared against the RUN's own start, so the stale
  handles earlier runs left behind are not this run's to answer for.
- `owned_tab` — the tab the session CREATED, set once at attach and never repointed by an adopt.
  A handle without it either adopted a person's tab or predates the field, and closing it would
  destroy a tab this run did not make — so it is left alone, exactly as the util's own stop does.

Like every rung: at most ONCE per guard scope (`loop._tabs_asked`, re-seeded from the deferral by
`rebuild`), so one action settles it and an unreachable browser can never trap a run.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from rsched.engine.loop.run_context import work_dir

from . import finish_rungs

#: The rung's key — the one the deferral records and `frictions` counts it under.
KEY = "open_tabs"

#: Where the browser util keeps its session handles, relative to the run's working directory.
HANDLE_GLOB = "state/browser-session*.json"


def configure(loop) -> None:
    """This layer's run state: the rung's once-budget, built empty."""
    loop._tabs_asked = False


def rebuild(loop, events: list[dict]) -> None:
    """Re-seed the once-budget from this leg's scope, so a resume does not ask twice."""
    loop._tabs_asked = any(
        (ev.get("payload") or {}).get(KEY)
        for ev in events
        if ev.get("type") == "observation" and (ev.get("payload") or {}).get("kind") == "finish"
    )


def _run_started(ctx) -> float:
    """The run's start as a POSIX timestamp — the floor a handle's own `started` is read
    against. A resumed leg keeps the original stamp, so the whole run answers for its tabs.
    """
    try:
        return datetime.strptime(ctx.run_ts, "%Y%m%d-%H%M%S").replace(tzinfo=UTC).timestamp()
    except (AttributeError, TypeError, ValueError):
        return 0.0


def open_sessions(ctx) -> list[str]:
    """The session names this run attached and has not stopped, in a stable order.

    Fail-safe in one direction only: anything unreadable or unparseable yields NO session, so a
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
            continue        # adopted or legacy: not this run's tab to close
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


def unclosed(loop, ctx) -> tuple[str, dict] | None:
    """`(deferral, keys)` for a finish that leaves this run's own browser tabs open, else None."""
    if not finish_rungs.eligible(loop, ctx, KEY) or getattr(loop, "_tabs_asked", False):
        return None
    names = open_sessions(ctx)
    if not names:
        return None
    loop._tabs_asked = True
    return deferral(names), {KEY: names}
