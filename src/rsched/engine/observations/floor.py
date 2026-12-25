"""The renderer's two FLOORS: an error result every kind can word, and a renderer that raises
never ends the run — nor any resume, which renders the stored observation again.

`failed` words an `error` for every kind that does not claim to word its own (`OWN_ERRORS`).
`defect_text` is what the run reads when a renderer raised: the raw result beside one line naming
the defect, a pure function of the observation so a replay rebuilds it byte for byte; `record`
files the defect, on the live turn only. In the suite a defect fails
(tests/support/render_guard.py).
"""

from __future__ import annotations

import json
import logging
import traceback

from rsched.health.log import log_health_event

log = logging.getLogger(__name__)

#: The health event a renderer defect files: an incident, so it has no repeat cooldown.
EVENT = "observation_render_failed"

#: The kinds whose OWN renderer words an `error` result, reading it before any success field.
#: `llm` and `decide` are retired: listed so that a recorded failure keeps its original words.
OWN_ERRORS = frozenset({"read_file", "write_file", "edit_file", "memory_write", "util", "script",
                        "llm", "decide", "create_routine", "ask_user", "kill", "wait"})

#: How much of a raw result `defect_text` shows, so one defect cannot flood the context.
RAW_CAP_CHARS = 6_000


def failed(obs: dict, kind: str) -> str | None:
    """The wording of an `error` result for a kind that has none of its own, else None."""
    if kind in OWN_ERRORS or not (err := obs.get("error")):
        return None
    return f"OBSERVATION ({kind}{_subject(obs)} FAILED): {err}"


def _subject(obs: dict) -> str:
    """What the failed action was about, when the observation names it."""
    if obs.get("src"):
        return f" {obs['src']} → {obs.get('dst')}"
    return next((f" {obs[key]}" for key in ("path", "name", "handle") if obs.get(key)), "")


def describe(exc: BaseException) -> str:
    """The exception line plus the innermost frame — enough to find the renderer that broke."""
    frames = traceback.extract_tb(exc.__traceback__)
    if not frames:
        return f"{type(exc).__name__}: {exc}"
    path = frames[-1].filename.rsplit("/rsched/", 1)[-1]   # the same on every checkout
    return f"{type(exc).__name__}: {exc} at {path}:{frames[-1].lineno}"


def defect_text(obs: dict, exc: Exception) -> str:
    """What the run reads when its observation's renderer raised."""
    kind = obs.get("kind")
    log.error("the observation renderer raised on a %r result", kind, exc_info=exc)
    raw = json.dumps({k: v for k, v in obs.items() if k != "media"},
                     ensure_ascii=False, default=str)
    if len(raw) > RAW_CAP_CHARS:
        raw = f"{raw[:RAW_CAP_CHARS]} […{len(raw) - RAW_CAP_CHARS} more chars]"
    return (f"OBSERVATION ({kind} — the engine could not word this result: {describe(exc)}. "
            "That is a defect in the engine, not in your input; your action's result follows "
            f"exactly as recorded, so read it as the outcome):\n{raw}")


def record(ctx, obs: dict, defect: str) -> None:
    """Name the defect in the transcript and the health log — once, on the live turn."""
    kind = obs.get("kind")
    ctx.transcript.event("error", {"where": "render", "kind": kind, "message": defect},
                         turn=ctx.turn)
    log_health_event(ctx.server.routines_home, EVENT, routine=ctx.routine.slug,
                     run_id=ctx.run_id,
                     detail=f"{kind} result: {defect} — the run read the raw result and went on")
