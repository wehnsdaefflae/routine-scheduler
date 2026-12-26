"""An action's result → the next user message, the same words live and on a resumed leg's replay.

`render_observation` picks the wording: a result the engine did not execute, an error, then the
kind's own renderer from the family modules' `RENDERERS` tables. It never raises — a renderer
that breaks costs the run one line, not the run (`floor`). `with_tails` / `tails_of` keep what
rode the message after the result, so the replay adds it back verbatim.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from rsched.engine.actions import thenscript
from rsched.engine.actions.replyactions import unexecuted_note
from rsched.engine.goals.goalops import format_goal
from rsched.engine.jobs.ops import format_job
from rsched.engine.loop.unknownoutcome import format_unknown
from rsched.engine.models.listmodels import format_models
from rsched.runs.transcript import PERFORMED

from . import (
    asks,
    children,
    commands,
    files,
    floor,
    holds,
    library,
    memory,
    outputs,
    performed,
    reports,
    retired,
    routines,
)

#: The kinds whose own renderer words a REFUSAL (a `reason` instead of a result). Every other
#: kind's refusal is worded generically, because its renderer reads result fields a refused
#: action never produced.
_OWN_REFUSALS = frozenset({"child", "detach", "create_routine", "manage_lane"})

#: The observation payload key its tails are recorded under.
TAILS = "tails"


def format_observation(obs: dict) -> str:
    """The user message an observation becomes; never raises."""
    return render_observation(obs)[0]


def render_observation(obs: dict) -> tuple[str, str | None]:
    """`format_observation`, plus the DEFECT when the kind's renderer raised (None otherwise) —
    the run then reads the raw result instead.
    """
    try:
        if stub := same_result_line(obs):
            return stub, None
        return (performed.lead(obs) + _body(obs) + _spill_note(obs)
                + unexecuted_note(obs.get("not_executed"),
                                  str(obs.get("chain_stopped") or ""))), None
    except Exception as exc:  # the floor: any renderer defect costs a line, never the run
        return floor.defect_text(obs, exc), floor.describe(exc)


def live_observation(obs: dict, ctx) -> str:
    """The rendering a LIVE turn appends: a renderer defect is recorded here, once, while a
    replay renders the same words and records nothing.
    """
    text, defect = render_observation(obs)
    if defect is not None:
        floor.record(ctx, obs, defect)
    return text


def with_tails(payload: dict, tails: str) -> dict:
    """The observation as the transcript keeps it, with the text that rode its message after the
    result (reminder note, rule line, budget remainder, …) — the payload itself when none did.

    The RENDERED text is recorded, never the facts behind it: re-rendering against a new leg
    would word another budget, and the replayed prompt would no longer match the cached one.
    """
    return {**payload, TAILS: tails} if tails else payload


def tails_of(payload: dict) -> str:
    """The tails recorded on an observation payload, "" for one that carried none."""
    value = payload.get(TAILS)
    return value if isinstance(value, str) else ""


def same_result_line(obs: dict) -> str:
    """The one line standing in for a result the run was ALREADY shown, unchanged — or "" for
    one that `engine/loop/repetition.py` did not mark so. The record keeps the full result.
    """
    turn = obs.get("same_as_turn")
    if not isinstance(turn, int):
        return ""
    return (f"OBSERVATION ({obs.get('kind')}): the SAME result turn {turn} returned — "
            f"{obs.get('same_chars', '?')} characters, unchanged, so it is not repeated here; "
            "it is above in this conversation. Re-running this unchanged will return it again.")


def _body(obs: dict) -> str:
    """The result in words, before the notes that ride every kind."""
    kind = str(obs.get("kind") or "")
    if (text := _not_executed(obs, kind)) is not None:
        return text
    if (text := _background(obs, kind)) is not None:
        return text
    if (text := floor.failed(obs, kind)) is not None:
        return text
    if kind in thenscript.HOSTS and (thenscript.FIELD in obs or thenscript.SKIPPED in obs):
        return _with_script(obs)
    if renderer := RENDERERS.get(kind):
        return renderer(obs)
    return _worded_by_its_handler(obs, kind)


def _not_executed(obs: dict, kind: str) -> str | None:
    """The wording of an action the engine did NOT execute — a hold, a finish the gate set
    aside, a refusal recorded before dispatch, a handler that raised. None for a real result.
    """
    if kind in holds.RENDERERS:
        return holds.RENDERERS[kind](obs)
    if kind == PERFORMED:
        return performed.not_performed(obs)
    if kind == "finish" and obs.get("rejected") and obs.get("message"):
        # a finish the gate set aside: the stored deferral message is what the model read
        return str(obs["message"])
    if obs.get("rejected") and obs.get("reason") and kind not in _OWN_REFUSALS:
        return f"OBSERVATION ({kind} REJECTED): {obs['reason']}"
    if obs.get("root_check"):
        # the root command check held it, whatever its kind (engine/asks/rootcheck.py)
        name = f" {obs['name']}" if obs.get("name") else ""
        return f"OBSERVATION ({kind}{name} NOT run): {obs['error']}"
    if obs.get("engine_error"):
        # a handler that RAISED — never the kind's renderer, which reads keys a crash never set
        return f"OBSERVATION ({kind} FAILED — engine error): {obs['error']}"
    return None


def _background(obs: dict, kind: str) -> str | None:
    """A background call that started, or ended without a result — neither carries the fields
    its kind's renderer reads. None for a landed one, which its kind words.
    """
    if not obs.get("background"):
        return None
    if obs.get("started"):
        return (f"OBSERVATION ({kind} STARTED IN THE BACKGROUND as "
                f"`{obs.get('handle')}`): {obs.get('note') or ''}").rstrip()
    if not (obs.get("abandoned") or obs.get("cancelled")):
        return None
    ended = "CANCELLED" if obs.get("cancelled") else "ABANDONED"
    return (f"OBSERVATION ({kind} background call `{obs.get('handle')}` {ended}, started "
            f"on turn {obs.get('started_turn')}): {obs.get('note') or ''}").rstrip()


def _with_script(obs: dict) -> str:
    """A write or edit that carried a script: the change in its own words, then the script in
    its own. The notes that ride the whole action are added once, after both.
    """
    change = _body({k: v for k, v in obs.items()
                    if k not in (thenscript.FIELD, thenscript.SKIPPED)})
    if skipped := obs.get(thenscript.SKIPPED):
        return f"{change}\n[then_script NOT run] {skipped}"
    return f"{change}\n{_body(obs[thenscript.FIELD])}"


def _spill_note(obs: dict) -> str:
    """The pointer to a spilled output, for every kind whose own renderer does not place it."""
    return "" if obs.get("kind") in commands.RENDERERS else outputs.pointer_note(obs)


def _do_nothing(obs: dict) -> str:
    return (f"OBSERVATION (do_nothing — recorded, nothing was done): "
            f"{obs.get('reasoning') or ''}\nThis statement grounds no claim: a top-level "
            f"finish(ok) still needs an action that actually established something.")


#: Every action kind this package words -> its renderer.
RENDERERS: dict[str, Callable[[dict], str]] = {
    "do_nothing": _do_nothing,
    **commands.RENDERERS, **files.RENDERERS, **memory.RENDERERS, **library.RENDERERS,
    **children.RENDERERS, **routines.RENDERERS, **reports.RENDERERS, **asks.RENDERERS,
    **retired.RENDERERS,
}


def _worded_by_its_handler(obs: dict, kind: str) -> str:
    """The kinds whose handler's own module holds their wording, then the raw result, cut."""
    for fmt in (format_models, format_job, format_goal, format_unknown):
        if (out := fmt(obs, kind)) is not None:
            return out
    return f"OBSERVATION ({obs.get('kind')}): {json.dumps(obs, ensure_ascii=False)[:500]}"
