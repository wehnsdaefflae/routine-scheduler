"""What comes DOWN the escalation ladder: the directive a supervisor answers a dispatch with.

A directive binds a run, so a malformed one is refused, never repaired. `continue` carries no
instruction and renders to nothing: a healthy run must never learn it is watched, because a
repeated signal in a prompt becomes what the run optimizes against.
"""

from __future__ import annotations

import json
from typing import Any

#: What a supervisor may conclude.
VERDICTS = ("on_track", "drifting", "stalled", "infeasible")

#: What it may do about it. `continue` is the only one that injects nothing.
DISPOSITIONS = ("continue", "redirect", "narrow", "abort_and_report")

#: The longest instruction: anything longer is rewriting the recipe, which a directive may not do.
MAX_INSTRUCTION_LINES = 5


def parse_directive(summary: str, *, cap: int) -> dict | None:
    """The directive in a rung's finish summary, or None when it holds no valid one. Prose around
    the JSON object is tolerated; a malformed object is not.
    """
    start, end = summary.find("{"), summary.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        return validate_directive(json.loads(summary[start:end + 1]), cap=cap)
    except ValueError:
        return None


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


def validate_directive(directive: Any, *, cap: int) -> dict:
    """The directive, or a ValueError naming the field that is wrong.

    `cap` is the turn interval, and `next_rung_in` is clamped to it: a supervisor may look again
    sooner, but a longer interval would let it switch itself off.
    """
    _require(isinstance(directive, dict), "a directive must be a JSON object")
    d = dict(directive)

    verdict = d.get("verdict")
    _require(verdict in VERDICTS,
             f"verdict must be one of {list(VERDICTS)}, got {verdict!r}")
    disposition = d.get("disposition")
    _require(disposition in DISPOSITIONS,
             f"disposition must be one of {list(DISPOSITIONS)}, got {disposition!r}")

    instruction = d.get("instruction") or []
    _require(isinstance(instruction, list),
             "instruction must be a list of lines, one thing to do per line")
    _require(all(isinstance(x, str) for x in instruction),
             "every instruction line must be a string")
    _require(len(instruction) <= MAX_INSTRUCTION_LINES,
             f"instruction may carry at most {MAX_INSTRUCTION_LINES} lines, got "
             f"{len(instruction)} — a longer one is rewriting the recipe, which a directive "
             f"may never do")

    if disposition == "continue":
        _require(not instruction,
                 "a `continue` disposition must carry no instruction: a healthy run's context "
                 "stays untouched, or the ladder becomes a countdown the run optimizes against")
    else:
        _require(bool(instruction),
                 f"a `{disposition}` disposition must say what to do instead — a redirect with "
                 f"nothing in it is a stall wearing a verdict")

    if (sooner := d.get("next_rung_in")) is not None:
        _require(isinstance(sooner, int) and not isinstance(sooner, bool),
                 "next_rung_in must be a whole number of turns")
        _require(sooner >= 1, "next_rung_in must be at least 1 turn")
        d["next_rung_in"] = min(sooner, cap)

    if d.get("next_look") is not None:
        _require(isinstance(d["next_look"], str), "next_look must be one line of prose")

    return d


def render_directive(directive: dict, *, rung: int) -> str:
    """The directive as the worker reads it, an instruction in its conversation; "" for a
    `continue`, which the caller files as no message at all.
    """
    if directive.get("disposition") == "continue":
        return ""

    lines = [(f"OVERSIGHT DIRECTIVE (rung {rung}) — verdict: {directive.get('verdict')} · "
              f"disposition: {directive.get('disposition')}")]
    lines.extend(f"- {line}" for line in directive.get("instruction") or [])
    if directive.get("next_look"):
        lines.append(f"Next rung will look at: {directive['next_look']}")
    lines.append("This came from a supervisor that cannot see your context and that you cannot "
                 "see. A user message outranks it. If it contradicts something it could not "
                 "have known, say so once in your next dispatch.")
    return "\n".join(lines)
