"""The finish gate's own safety net: a guard that RAISES must not cost the run its summary.

`gate.check_finish` is a set of guards over an ending the run has already authored. An exception
inside it is the mechanism failing, not a verdict on the ending, so the run FINISHES on its own
authored status and summary and the failure becomes a `finish_gate_failed` health event —
distinct from a gate that rejected (which defers) and from an engine crash. `RunAborted`,
`KeyboardInterrupt` and `SystemExit` are not caught: those are the engine being stopped on
purpose. The classic cause is BUILD SKEW (a release landing mid-run), so the gate is also
pinned at run start (`pin`).
"""

from __future__ import annotations

import traceback
from types import ModuleType
from typing import Any

from rsched.engine.loop import buildskew
from rsched.engine.loop.control import RunAborted
from rsched.engine.loop.run_context import RunContext
from rsched.health.log import log_health_event

#: The health event this guard files. An INCIDENT, so it has no repeat cooldown in
#: `health.vocab`: two broken finishes are two facts.
EVENT = "finish_gate_failed"

#: The finish path, resolved ONCE (`pin`) and read from here by every finish after it.
_PINNED: dict[str, ModuleType] = {}


def pin() -> ModuleType:
    """Resolve the finish path NOW and keep it — the engine's defence against a release that
    lands while a run is in flight.

    The import resolves the gate and its whole subtree fresh from disk when first run; left
    until the finish turn, that may be after a release. Called at run START
    (`loopsetup.configure`) so caller and held objects come from one build. Objects created
    later from a newer module remain possible — `engine/loop/buildskew.py` names those.

    Idempotent, and safe to skip: an unpinned caller resolves the gate on first use.
    """
    if "gate" not in _PINNED:
        # Lazy because a module-scope import of the gate makes an import cycle at boot. Safe
        # where the gate's own would not be: a pass-through naming no symbol of the gate's.
        from . import gate
        _PINNED["gate"] = gate
    return _PINNED["gate"]


def check_finish_or_stand(loop: Any, action: dict, ctx: RunContext) -> str | None:
    """`gate.check_finish`, but a raising guard ends the run instead of killing it.

    Returns what the gate returns — a status when the finish STANDS, `None` when a guard set it
    aside for another turn — and on an unexpected exception returns the status of a finish
    carried through on the model's own summary.
    """
    try:
        return pin().check_finish(loop, action, ctx)
    except (RunAborted, KeyboardInterrupt, SystemExit):
        raise
    except Exception as exc:  # the guard failed, not the finish
        detail = traceback.format_exc()
        # name a mid-run release as the cause where knowable, not a bare AttributeError
        skew = buildskew.from_error(exc) if isinstance(exc, AttributeError) else ""
        ctx.transcript.event("error", {
            "where": "finishgate",
            "error": detail[-2000:],
            "stood": True,
            **({"build_skew": skew} if skew else {}),
            "note": ("the finish gate raised; the run finished on its own authored summary "
                     "(F658) — the guards did not run, so nothing was checked"
                     + (f". {skew}" if skew else "")),
        })
        tail = f" — the finish STOOD on its authored summary{'. ' + skew if skew else ''}"
        log_health_event(ctx.server.routines_home, EVENT,
                         routine=ctx.routine.slug, run_id=ctx.run_id,
                         detail=f"{_one_line(detail, max(500 - len(tail), 80))}{tail}",
                         status=str(action.get("status") or ""),
                         build_skew=skew or None)
        final = action.get("final")
        return loop._finish_run(action["status"], action["summary"], authored=True,
                                reply_to=action.get("reply_to"),
                                final=final if isinstance(final, bool) else None)


def _one_line(formatted: str, limit: int = 500) -> str:
    """The exception line plus the innermost frame — what a reader of the health stream needs to
    recognise the failure without opening the transcript.

    `limit` is how much of the 500-char health `detail` this part may spend, so a build-skew
    diagnosis riding along is not truncated away.
    """
    lines = [ln.strip() for ln in formatted.strip().splitlines() if ln.strip()]
    if not lines:
        return "the finish gate raised"
    frames = [ln for ln in lines if ln.startswith("File ")]
    where = f" at {frames[-1]}" if frames else ""
    return f"{lines[-1]}{where}"[:limit]
