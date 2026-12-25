"""How an action RENDERS in one line: its brief value, and its canonical line.

THE CANONICAL LINE IS A MATCH TARGET: a consequence reminder's regex, a rule's relevance trigger
and the wrong-turn specimen are matched against — and shown as — this one string. So every kind
renders what its turn ADDRESSED, even when that lives in another field than the usual one, and
both functions are pure in the action: a line re-rendered on replay must be the line the live run
rendered. The per-kind tables they read are `core/actionkinds.py`.
"""

from __future__ import annotations

from rsched.core.actionkinds import BRIEF_FIELD, LIST_KINDS, MODAL_KINDS, SEARCH_FIELD

from . import writeform


def write_mode(action: dict) -> str:
    """The form a modal write takes: `delete`, `edit` (an anchor), `install` (a util from a
    file), `create` (whole content, target absent), `replace` (whole content) — "" when it names
    none of them.

    `create` is the one form that cannot be DERIVED here: whether the target exists is a fact
    about the disk. It is stamped once at the judge seam and read back off the action
    (`writeform.py`), so a caution about whole-note REPLACEMENT does not match a creation.
    """
    if action.get("delete"):
        return "delete"
    if action.get("anchor") is not None:
        return "edit"
    if action.get("path") and action.get("kind") == "write_util":
        return "install"
    if action.get("content") is None:
        return ""
    return writeform.CREATE_MODE if writeform.is_stamped(action) else "replace"


def brief_value(action: dict) -> str:
    """The VALUE of the action's most identifying field — no kind, no truncation (callers that
    record a turn store the kind separately and apply their own width).
    """
    kind = str(action.get("kind") or "")
    if kind == "ask_user" and action.get("questions"):
        return _batch_brief(action["questions"])
    return str(action.get(BRIEF_FIELD.get(kind, ""), "") or "")


def _batch_brief(batch: list) -> str:
    """A `questions` batch in one line: the first question plus the count, standing in for the
    top-level `question` a batch does not have.
    """
    first = batch[0] if batch and isinstance(batch[0], dict) else {}
    return f"{first.get('question') or ''} (+{len(batch) - 1} more)"


def _identified(action: dict, kind: str) -> str:
    """`<field>=<value>` for the field that identifies this action, or "" for a kind that has
    none set — the primary field first, then `SEARCH_FIELD`, then the batch brief.

    A `memory_read` carrying BOTH `name` and `args` renders both: that pair is its own read (the
    words found inside that one note), and showing one of them would name a different turn.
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
    """THE canonical one-line rendering of an action — the stable, legible string identifying
    what a turn actually did. The forms:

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
                                      one (`SEARCH_FIELD`) is identified by THAT — as the bare
                                      kind, no pattern could match the turn
        memory_write name=n mode=edit a write with several FORMS (`MODAL_KINDS`) says which:
                                      replace, edit, delete, create (write_util: install too)
        children                      a kind with no identifying field is just itself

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
