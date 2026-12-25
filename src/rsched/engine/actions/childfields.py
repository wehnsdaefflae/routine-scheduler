"""The `child` kind's own fields: the scheduling `mode`, and what each mode may carry.

ONE kind, because a child run is one concept — its own directory, budget slice, fresh context
and hand-back — scheduled parallel or sequential; `mode` is where that choice lives. The per-mode
rules are here because the validator's field table can only demand a field of both modes, and
`turns` on a parallel child deserves a sentence rather than silence.
"""

from __future__ import annotations

#: The scheduling modes, in the vocabulary `engine/children/child.py` owns. `parallel` is the
#: default because it needs no coordination from the caller.
MODES = ("parallel", "sequential")
DEFAULT_MODE = "parallel"

#: The schema property BOTH kinds carrying a `mode` share — a child run's scheduling and
#: ask_user's blocking/deferred. One JSON-schema property cannot hold two enums, so the union
#: lives here (beside the kind whose vocabulary it mostly is) and each kind's own validator
#: refuses the other's values: `mode_problems` below, `grammar.field_problems` for the ask.
MODE_FIELD_SHARED = {
    "type": "string",
    "enum": [*MODES, "blocking", "deferred"],
    # The child's part is ONE kind-led clause with no `·` inside it: the projection splits on
    # `·` and keeps a clause naming no kind for EVERY kind taking the field (kindsurface), so a
    # `·` there would ship ask_user the child's scheduling and vice versa.
    "description": (
        "child: WHEN this child run is scheduled — `parallel` (the default) runs it beside "
        "you, so you keep working and are notified when it exits; `sequential` runs it as an "
        "ordered step, for decomposing a large task: it does not block you either, so to keep "
        "the order `wait` for it before starting the next one and fold its result into that "
        "brief"
        " · ask_user: wait for the answer vs file it and continue (default deferred)"),
}


def mode_of(action: dict) -> str:
    """The mode this call asks for, defaulted. An unknown value is returned as written for
    `mode_problems` to report — never silently corrected.
    """
    raw = str(action.get("mode") or "").strip()
    return raw or DEFAULT_MODE


def mode_problems(action: dict) -> list[str]:
    """What is wrong with this `child` call's mode and its mode-specific fields, as sentences
    that teach the correct call.

    Two mistakes that would otherwise pass silently: an unknown mode, and `turns` on a parallel
    child, which takes half the parent's remaining turns whatever `turns` says.
    """
    problems = []
    raw = str(action.get("mode") or "").strip()
    if raw and raw not in MODES:
        problems.append(
            f"mode {raw!r} is not a child run's scheduling — it is one of "
            f"{', '.join(MODES)} (default {DEFAULT_MODE}): `parallel` runs the child beside "
            "you, `sequential` runs it as an ordered step you wait for.")
    if action.get("turns") is not None and mode_of(action) == "parallel":
        problems.append(
            "`turns` is a SEQUENTIAL child's budget: a parallel child takes half your "
            "remaining turns. Set mode 'sequential' if you meant to budget this child, or "
            "drop `turns`.")
    return problems
