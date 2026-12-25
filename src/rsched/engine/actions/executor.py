"""The EFFECT kinds' table: a validated action dispatched to the handler that performs it.

`DISPATCH` covers `util`, `shell`, the file kinds, the name-addressed stores (memory notes,
rules) and `list_models`. `script` is NOT in the table: its call-time secret gate must run
first, so `route.py` — which gates `util` the same way — reaches it by name, and a caller of
`dispatch` cannot run one ungated. Every other kind has a handler of its own in `route.py`,
and `finish` never leaves the loop.
"""

from __future__ import annotations

from collections.abc import Callable

from rsched.engine.files.fsops import do_delete, do_mkdir, do_move
from rsched.engine.files.mediaops import do_view_image
from rsched.engine.files.read import do_read_file
from rsched.engine.files.write import do_edit_file, do_write_file
from rsched.engine.loop.run_context import RunContext
from rsched.engine.memory.notebook import do_memory_read, do_memory_write
from rsched.engine.models.listmodels import do_list_models

from .readrule import do_read_rule
from .shellcall import do_shell
from .utilcall import do_util

#: effect kind → the handler returning its observation.
DISPATCH: dict[str, Callable[[dict, RunContext], dict]] = {
    "util": do_util,
    "shell": do_shell,
    "read_file": do_read_file,
    "view_image": do_view_image,
    "write_file": do_write_file,
    "delete": do_delete,
    "move": do_move,
    "mkdir": do_mkdir,
    "edit_file": do_edit_file,
    "memory_read": do_memory_read,
    "memory_write": do_memory_write,
    "read_rule": do_read_rule,
    "list_models": lambda _action, ctx: do_list_models(ctx),
}


def dispatch(action: dict, ctx: RunContext) -> dict:
    """The observation of one effect action. Raises `KeyError` for a kind the table lacks."""
    return DISPATCH[action["kind"]](action, ctx)
