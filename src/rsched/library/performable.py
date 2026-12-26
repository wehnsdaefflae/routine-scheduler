"""What a rule's assist may PERFORM: the kinds of action the engine may run on a rule's behalf
with no turn of the run's, and why every other kind is refused.

A performed action was chosen by a document, not by the run it happens in. So it may look
something up or run a tool the routine already has, and nothing else: it can never end the run,
speak for it, ask or reach a person, start work, or carry text or code of its own into a file.
Whether THIS routine may make the call is asked when it fires (`engine/actions/perform.py`).
"""

from __future__ import annotations

from rsched.core.actionkinds import KINDS

#: kind -> (the fields it must have, the fields it may have). `args` and `paths` are lists of
#: strings, the numbers whole; every other field is one string.
PERFORMABLE: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "read_rule": (("name",), ()),
    "read_file": (("path",), ("start_line", "max_lines")),
    "script": (("name",), ("args", "timeout_s")),
    "util": (("name",), ("args", "timeout_s")),
}
_LISTS = frozenset({"args"})
_NUMBERS = frozenset({"start_line", "max_lines", "timeout_s"})

#: Why a kind is never performed, by what it would do. With PERFORMABLE it covers every kind, so
#: a new kind is a decision here.
_NEVER: dict[str, tuple[str, ...]] = {
    "it ends the run or accounts for it, which only the run may do":
        ("finish", "do_nothing", "job", "goal"),
    "it would put a question to a person that the run did not ask": ("ask_user",),
    "it would speak to somebody else in the run's name": ("report",),
    "it would start, steer or stop other work":
        ("child", "detach", "children", "kill", "wait", "schedule_run", "create_routine",
         "manage_lane"),
    "it would change files or the shared library with nobody looking at the result; a script of "
    "the routine's own can keep a file":
        ("write_file", "edit_file", "delete", "move", "mkdir", "memory_write", "write_util",
         "remove_util", "write_rule"),
    "a rule must not carry code; name one of the routine's scripts": ("shell",),
    "it is another spelling of a util call; name the util": ("websearch", "code_search"),
    "it is a lookup whose worth only the run can judge":
        ("memory_read", "view_image", "list_models"),
}
NEVER: dict[str, str] = {kind: why for why, kinds in _NEVER.items() for kind in kinds}


def problem(action: object) -> str:
    """Why this `perform:` object may not stand in a rule; "" when it may."""
    if not isinstance(action, dict):
        return "'perform' must be a mapping: the action's kind and its fields"
    kind = action.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        return f"'perform' names no action kind ({kind!r}); it may be one of {list(PERFORMABLE)}"
    if kind not in PERFORMABLE:
        return (f"kind={kind} is never performed for a rule: {NEVER[kind]}. A rule may perform "
                f"{list(PERFORMABLE)}")
    required, optional = PERFORMABLE[kind]
    if stray := sorted(str(k) for k in set(action) - {"kind", *required, *optional}):
        return (f"'perform' field(s) {stray} do not belong to a performed {kind}, which takes "
                f"{[*required, *optional]}")
    for name in required:
        if not str(action.get(name) or "").strip():
            return f"a performed {kind} needs a non-empty {name!r}"
    return next((found for name, value in action.items() if (found := _shape(name, value))), "")


def _shape(name: str, value: object) -> str:
    """Why a field's value is not of the field's type; "" when it is."""
    if name in _LISTS:
        ok = isinstance(value, list) and all(isinstance(v, str) for v in value)
        return "" if ok else f"'perform' {name!r} must be a list of strings (quote a number)"
    if name in _NUMBERS:
        ok = isinstance(value, int) and not isinstance(value, bool) and value > 0
        return "" if ok else f"'perform' {name!r} must be a whole number above 0"
    return "" if isinstance(value, str) else f"'perform' {name!r} must be a string"
