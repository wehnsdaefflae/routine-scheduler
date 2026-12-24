"""How an action RENDERS — its one-line brief and its canonical match target.

A sibling of `actionschema.py` rather than part of it: that file is the action contract as DATA,
and rendering reads the contract without belonging to it. Every name below is re-exported from
`actionschema`, which is where importers read them.

THE CANONICAL LINE IS A MATCH TARGET, which is why a rendering that identifies nothing is a
defect and not a cosmetic flaw: a consequence reminder's regex, a rule's relevance trigger and
the `wrong_turn_detected` row's `action_line` specimen are all matched against — and shown as —
this one string. So every kind renders what its turn ADDRESSED, even when that lives in a field
other than the usual one: a batched `ask_user` carries `questions` rather than `question`, and a
`memory_read` searching past runs carries `args` rather than `name`. Rendering either as the
bare kind leaves a `^ask_user ` or `^memory_read ` pattern matching nothing at all.
"""

from __future__ import annotations

from . import writeform
from .schema import schema_questions

# The one field that best identifies a turn of each kind — the one-line "briefs" used by
# turn records, compaction digests, and transcript replay.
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
#: `canon` renders, and the reminder gate accepts, as `<kind> paths=<a,b>`.
LIST_KINDS = ("read_file", "view_image")

#: Where a kind's identity lives when `BRIEF_FIELD`'s single field is EMPTY — the same action
#: addressing a different thing. A `memory_read` reads a note by `name`, searches past runs by
#: `args`, or searches INSIDE that note with both; `_identified` renders whichever are set, so
#: the three addressings are three distinct strings. (A BATCHED `ask_user` needs no entry:
#: `brief_value` stands its batch in through `schema_questions.batch_brief`, and `canon` reads
#: that below.)
SEARCH_FIELD = {"memory_read": "args"}
#: The kinds that write in more than one FORM, whose consequences differ completely: `content`
#: replaces the whole target, `anchor` edits it in place, `delete`/`path` are their own acts.
#: `canon` renders the form as `mode=`, so a reminder can guard the destructive one alone.
MODAL_KINDS = ("memory_write", "write_util")


def write_mode(action: dict) -> str:
    """The form a modal write takes: `delete`, `edit` (an anchor), `install` (a util from a
    file), `create` (whole content, target absent), `replace` (whole content) — "" when it names
    none of them.

    `create` is the one form this function cannot DERIVE: whether the target exists is a fact
    about the disk, and this is a pure function of the action (which `hold.rearm` and every
    replay depend on — see `engine/actions/writeform.py`). It is stamped once at the judge seam and
    read back off the action here, so a caution about whole-note REPLACEMENT stops matching the
    creations it could never apply to.
    """
    if action.get("delete"):
        return "delete"
    if action.get("anchor") is not None:
        return "edit"
    if action.get("path") and action.get("kind") == "write_util":
        return "install"
    if action.get("content") is None:
        return ""
    return writeform.CREATE_MODE if getattr(action, writeform.CREATES_KEY, False) else "replace"


def brief_value(action: dict) -> str:
    """The VALUE of the action's most identifying field — no kind, no truncation (callers that
    record a turn store the kind separately and apply their own width).
    """
    kind = str(action.get("kind") or "")
    if kind == "ask_user" and action.get("questions"):
        return schema_questions.batch_brief(action["questions"])
    return str(action.get(BRIEF_FIELD.get(kind, ""), "") or "")


def _identified(action: dict, kind: str) -> str:
    """`<field>=<value>` for the field that identifies this action, or "" for a kind that has
    none set — the primary field first, then `SEARCH_FIELD`, then the batch brief.

    A `memory_read` carrying BOTH `name` and `args` renders both, because that pair is its own
    read — the words found inside that one note (engine/memory/notegrep.py) — and a specimen showing
    only one of them would name a turn that did something else.
    """
    parts = []
    for field in (BRIEF_FIELD.get(kind, ""), SEARCH_FIELD.get(kind, "")):
        raw = action.get(field) if field else None
        value = ",".join(str(x) for x in raw) if isinstance(raw, list) else str(raw or "")
        if value:
            parts.append(f"{field}={value}")
    if not parts and (brief := brief_value(action)):
        parts.append(f"{BRIEF_FIELD.get(kind, 'brief')}={brief}")
    return " ".join(parts)


def canon(action: dict) -> str:
    """THE canonical one-line rendering of an action — the stable, legible string identifying what
    a turn actually did.

    This is the documented MATCH TARGET — a reminder regex, a rule's relevance trigger, a
    history-recall overlap all match against it, and what matched is shown with the same string,
    so precision and recall stay tunable. The forms:

        util:code-search map --json   a util call is identified by its name AND its arguments —
                                      `util:code-search` alone cannot tell `map` from a search
        script:store stage --note x   the routine's own script, the same way and for the same
                                      reason: `script name=store` cannot tell `stage` from `drop`
        job:checkpoint nanogeofeld   a job turn by its verb and the job it acts on
        shell: rm -rf build/          the command IS the action; a `command=` label adds nothing
        read_file paths=a.md,b.md     `read_file` and `view_image` carry a LIST (`paths`), not
                                      the singular field
        write_file path=state/x.json  every other kind names its field, so the string says what
                                      it is (`finish status=ok` too)
        memory_read args=a,b          a kind whose identity is in ANOTHER field than the usual
                                      one (`SEARCH_FIELD`) is identified by THAT — rendering it
                                      as the bare kind made every pattern miss the turn
        memory_write name=n mode=edit a write with several FORMS (`MODAL_KINDS`) says which:
                                      replace, edit, delete, create (write_util: install too) —
                                      `create` is stamped at the judge seam, never derived here
                                      (engine/actions/writeform.py)
        subruns                       a kind with no identifying field is just itself

    Untruncated on purpose: a truncated match target would change what a regex can see.
    """
    kind = str(action.get("kind") or "?")
    if kind in ("job", "goal"):
        # the verb is what the turn DID — `job id=x` cannot tell an open from a checkpoint
        tid = str(action.get("id") or "")
        return f"{kind}:{action.get('verb') or '?'}{f' {tid}' if tid else ''}"
    if kind in ("util", "script"):
        args = action.get("args")
        tail = " ".join(str(a) for a in args) if isinstance(args, list) else ""
        return f"{kind}:{action.get('name') or '?'}{f' {tail}' if tail else ''}"
    if kind == "shell":
        return f"shell: {action.get('command') or ''}".rstrip()
    if kind in LIST_KINDS and isinstance(action.get("paths"), list) and action["paths"]:
        return f"{kind} paths={','.join(str(x) for x in action['paths'])}"
    identified = _identified(action, kind)
    if kind in MODAL_KINDS and (mode := write_mode(action)):
        identified = f"{identified} mode={mode}".strip()
    return f"{kind} {identified}" if identified else kind
