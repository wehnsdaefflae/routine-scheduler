"""The ACTION VOCABULARY: every kind a turn may emit, and the per-kind tables read by layers
below the engine — the capability vocabulary, the reminder checks, the workflow linter.

Data only, so any package may import it. What each kind's fields are, and the flat schema they
ride in, is the engine's (`engine/actions/validate.py`, `engine/actions/actionschema.py`).
"""

from __future__ import annotations

#: Every action kind, in the order every surface lists them.
KINDS = ("util", "websearch", "code_search", "write_util", "remove_util",
         "read_file", "view_image", "write_file", "delete", "move", "mkdir", "edit_file",
         "memory_read", "memory_write", "read_rule", "write_rule",
         "script", "shell",
         "child", "detach",
         "schedule_run", "create_routine", "manage_lane",
         "job", "goal",
         "list_models", "children", "kill", "wait", "ask_user", "report", "do_nothing", "finish")

#: Kinds available on EVERY turn regardless of the workflow's `tools:` allowlist and the
#: capability layer: `finish` so a run can always end, `report` so work that is not the run's
#: task can always be routed when noticed, and `list_models` (read-only) so the per-call
#: `model` override is usable.
ALWAYS_KINDS = ("finish", "report", "list_models")

#: The kinds a run may mark `background: true`: reads and fetches, because their only effect IS
#: the observation. NOT here: every file, memory, util and rule WRITE (a later action could read
#: state it has not written yet), and the control kinds, which steer the run or are already
#: asynchronous (children). `shell` and `util` CAN write and declare no target, so a writing
#: command stays the caller's ordering hazard.
BACKGROUNDABLE_KINDS = ("util", "websearch", "code_search", "script", "shell",
                        "read_file", "view_image", "memory_read", "read_rule")

#: The catalog's own verbs, answered by the `util` action itself before the library is
#: consulted: discovery, never an execution to count or gate. No library util may take one of
#: these names.
PSEUDO_UTILS = ("list", "show", "search")

#: The one field that best identifies a turn of each kind — the one-line "briefs" used by turn
#: records, compaction digests and transcript replay, and the field a canonical line names.
BRIEF_FIELD = {"util": "name", "websearch": "args", "code_search": "args",
               "write_util": "name", "remove_util": "name", "read_file": "path",
               "view_image": "path", "script": "name", "shell": "command",
               "write_file": "path", "delete": "path", "move": "src",
               "mkdir": "path", "edit_file": "path", "memory_read": "name",
               "memory_write": "name", "read_rule": "name", "write_rule": "name",
               "child": "label",
               "detach": "label", "schedule_run": "target", "create_routine": "target",
               "manage_lane": "verb", "job": "id", "goal": "id", "kill": "n", "wait": "n",
               "ask_user": "question", "report": "title", "finish": "status"}

#: The kinds that may name several files at once (`paths`) where BRIEF_FIELD names one — what
#: the canonical line renders, and the reminder gate accepts, as `<kind> paths=<a,b>`.
LIST_KINDS = ("read_file", "view_image")

#: Where a kind's identity lives when `BRIEF_FIELD`'s single field is EMPTY — the same action
#: addressing a different thing. A `memory_read` reads a note by `name`, searches past runs by
#: `args`, or searches INSIDE that note with both.
SEARCH_FIELD = {"memory_read": "args"}

#: The kinds that write in more than one FORM, whose consequences differ completely: `content`
#: replaces the whole target, `anchor` edits it in place, `delete`/`path` are their own acts.
#: The canonical line renders the form as `mode=`, so a reminder can guard the destructive one;
#: each kind maps to the forms it can render (`canon.write_mode` derives which one).
MODAL_KINDS = {"memory_write": ("replace", "edit", "delete", "create"),
               "write_util": ("replace", "edit", "install")}
