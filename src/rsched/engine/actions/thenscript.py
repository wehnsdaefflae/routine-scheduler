"""THEN-SCRIPT — the field that lets a file change carry the script that checks it.

`write_file` and `edit_file` take an optional `then_script` — `["<name>", *args]` — run once
the change has landed, both results in one observation (`route.py` runs the pair), so checking
an edit does not cost a turn. Scoped to `script` on purpose: the riding call passes every gate
AS a script action (`riding`) — the validator, the pre-execution hold and the call-time secret
gate — where a util or a shell command would ride past every gate keyed on its own kind.
"""

from __future__ import annotations

from collections.abc import Callable

FIELD = "then_script"
#: The observation key that says the script was NOT run, and why.
SKIPPED = "then_script_skipped"
#: The kinds that may carry the field.
HOSTS = ("write_file", "edit_file")


def riding(action: dict) -> dict | None:
    """The script action riding this one, shaped exactly as if it had been emitted alone —
    which is what every gate it passes reads — or None.
    """
    argv = action.get(FIELD)
    if action.get("kind") not in HOSTS or not isinstance(argv, list) or not argv:
        return None
    return {"say": action.get("say", ""), "kind": "script", "name": str(argv[0]),
            "args": [str(a) for a in argv[1:]]}


def problems(obj: dict, validate: Callable[[dict], list[str]]) -> list[str]:
    """The field's problems: its shape, then whatever `validate` finds in the riding script
    judged as the script action it is — so a recipe whose `tools:` leave `script` out refuses
    it inside the schema-retry cycle, with the reason a bare `script` would get.
    """
    argv = obj.get(FIELD)
    if argv is None:
        return []
    script = riding(obj)
    if script is None or not all(isinstance(a, str) for a in argv) or not argv[0].strip():
        return [(f'kind={obj.get("kind")}: {FIELD} is ["<script-name>", ...args] — the name '
                 "of one of your scripts/ first, then its arguments, every item a string")]
    return [f"{FIELD}: {p}" for p in validate(script)]
