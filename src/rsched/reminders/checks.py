"""What a reminder may SAY — the write gate's checks on its kind, pattern, reach and caution.

One set of checks for the engine's `remind` field (inside the schema-retry cycle) and the
library linter, so a record the engine would refuse can never sit in the library looking valid.
Each check returns the sentence that teaches the correction, or None.
"""

from __future__ import annotations

import re

import regex

from .store import DEFAULT_KIND, KINDS, REACHES

MAX_REGEX_CHARS = 200
MAX_DESCRIPTION_CHARS = 400
_WORD = re.compile(r"[a-z_]+")
_LITERAL = re.compile(r"[^.^$*+?{}\[\]\\|()]*")
#: The quantifiers that let the character before them be absent (`x?`, `x*`, `x{0,1}`).
_OPTIONAL = ("?", "*", "{")
_FORMS = ("the forms are 'util:<name> <args…>', 'script:<name> <args…>', 'shell: <command>' "
          "and '<kind> <field>=<value>'")


def kind_problem(kind: object) -> str | None:
    """Why this trigger kind may not be stored — or None when it is one of `store.KINDS`.
    Refused here rather than defaulted: a hook stored under a kind its author did not mean
    would never fire, and the author would never learn why.
    """
    if kind in KINDS:
        return None
    return (f"remind.kind must be one of {', '.join(KINDS)} — it says WHAT the pattern is "
            f"tested against ({DEFAULT_KIND}: the canonical action string, before the action "
            "runs, the only kind that can HOLD it; result: the observation that came back; "
            "prose: this turn's `say`; turn:<moment>: that special turn)")


def regex_problem(pattern: object, kind: str = DEFAULT_KIND) -> str | None:
    """Why this pattern may not be stored — or None when it is usable. The canonical-form
    check applies to the `action` kind alone: it is about what an action renders as, and says
    nothing about a pattern aimed at an observation or at prose.
    """
    if not isinstance(pattern, str) or not pattern.strip():
        return "remind.regex must be a non-empty pattern over the canonical action string"
    if len(pattern) > MAX_REGEX_CHARS:
        return (f"remind.regex is {len(pattern)} characters — at most {MAX_REGEX_CHARS}; "
                "a pattern that long is matching a whole command, not a class of them")
    try:
        compiled = regex.compile(pattern)        # the engine the match itself runs on
    except regex.error as exc:
        return f"remind.regex is not a valid regular expression ({exc})"
    if compiled.search(""):
        return ("remind.regex matches the EMPTY string, so it would hold every action you "
                'take — anchor it to the action class you mean (e.g. "^util:fs-ops mv ")')
    return canon_problem(pattern) if kind == DEFAULT_KIND else None


def canon_problem(pattern: str) -> str | None:
    """Why a `^`-anchored pattern can never fire — its lead names a form no action renders as
    (`^script name=…`, `^shell:rm` where the rendering is `shell: rm`) — or None.

    Only the LITERAL lead is judged: the text after `^` up to where the pattern turns to regex
    syntax. A pattern that opens with a group, a class or a wildcard is the author's to aim.
    """
    # deferred: the action schema imports this module for its field caps
    from rsched.engine.actions.actionschema import KINDS as ACTION_KINDS

    if not pattern.startswith("^"):
        return None
    lead = _literal(pattern[1:])
    m = _WORD.match(lead)
    if not m:
        return None
    kind, rest = m[0], lead[m.end():]
    if kind not in ACTION_KINDS:
        # a prefix of kind names is fine: `^write` holds write_file and write_util alike
        prefix = not rest and any(k.startswith(kind) for k in ACTION_KINDS)
        return None if prefix else (f"remind.regex starts with {kind!r}; no action renders "
                                    f"that way — {_FORMS}")
    if kind in ("util", "script", "shell"):
        return _colon_form(kind, rest)
    return _field_form(kind, rest)


def _literal(text: str) -> str:
    """What `text` matches literally before it turns to regex syntax — minus its last character
    when a quantifier lets that one be absent.
    """
    lit = _LITERAL.match(text)
    lead = lit[0] if lit else ""
    return lead[:-1] if lead and text[len(lead):len(lead) + 1] in _OPTIONAL else lead


def _colon_form(kind: str, rest: str) -> str | None:
    """After a callable kind, the literal text must be on its way to `util:` / `script:` /
    `shell: ` — the colon, and for a shell command the space after it.
    """
    head = ": " if kind == "shell" else ":"
    if head.startswith(rest) or rest.startswith(head):
        return None
    what = "<command>" if kind == "shell" else "<name> <args…>"
    return f"a {kind} call renders as '{kind}:{' ' if kind == 'shell' else ''}{what}'"


def _field_form(kind: str, rest: str) -> str | None:
    """After `<kind>`, the literal text must be on its way to ` <field>=`; a kind with no
    identifying field renders as its bare name, so nothing may follow it.
    """
    # deferred: the action schema imports this module for its field caps
    from rsched.engine.actions.actionschema import BRIEF_FIELD, LIST_KINDS

    fields = ("path", "paths") if kind in LIST_KINDS else (BRIEF_FIELD.get(kind, ""),)
    if not fields[0]:
        return (None if not rest else
                f"a {kind} action renders as just '{kind}' — nothing follows it to match")
    if rest and not any(f" {f}=".startswith(rest) or rest.startswith(f" {f}=") for f in fields):
        return (f"a {kind} action renders as '{kind} {fields[0]}=<value>{_mode_tail(kind)}' "
                "and carries nothing else (no content, no anchor text) — match on the value")
    return None


def _mode_tail(kind: str) -> str:
    """` mode=<form>` for a kind whose canonical line names its write form, else ""."""
    # deferred: the action schema imports this module for its field caps
    from rsched.engine.actions.actionbrief import MODAL_KINDS

    if kind not in MODAL_KINDS:
        return ""
    return " mode=replace|edit|delete" + ("|install" if kind == "write_util" else "")


def reach_problem(reach: object) -> str | None:
    if reach in REACHES:
        return None
    return ('remind.reach must be "universal" (every routine whose action matches — a '
            'consequence any caller meets) or "listed" (only the routines whose settings list '
            "it — a caution for one kind of work)")


def description_problem(text: object, *, cap: bool = True) -> str | None:
    """Why this caution may not be stored — or None when it is usable.

    `cap=False` leaves the LENGTH out of the judgement, for the caller that clips an over-long
    caution instead of refusing it (`clip_description`): the field rides an action at no turn
    cost, and refusing the action over its rider would charge that turn. A record already on
    disk gets the full judgement.
    """
    if not isinstance(text, str) or not text.strip():
        return ("remind.description must say what the consequence IS — the caution is what "
                "the hold shows you")
    if cap and len(text) > MAX_DESCRIPTION_CHARS:
        # the refusal quotes the overflow, so its reader knows which sentence to drop
        over = len(text) - MAX_DESCRIPTION_CHARS
        return (f"remind.description is {len(text)} characters — at most "
                f"{MAX_DESCRIPTION_CHARS}; one or two sentences. Cut {over} "
                f"character{'' if over == 1 else 's'}: everything from "
                f"…{text[MAX_DESCRIPTION_CHARS:].strip()!r} is past the cap")
    return None


def clip_description(text: object) -> str:
    """The caution as it will be STORED: itself, or its first `MAX_DESCRIPTION_CHARS`. A clip
    is always told to the author (`clip_notice`).
    """
    return str(text or "")[:MAX_DESCRIPTION_CHARS]


def clip_notice(text: object) -> str:
    """What `clip_description` CUT, told to the author with the tail quoted — "" when nothing
    was cut.
    """
    whole = str(text or "")
    if len(whole) <= MAX_DESCRIPTION_CHARS:
        return ""
    over = len(whole) - MAX_DESCRIPTION_CHARS
    return (f"your description was {len(whole)} characters and the store kept the first "
            f"{MAX_DESCRIPTION_CHARS} — the caution a fire shows ENDS at "
            f"…{whole[:MAX_DESCRIPTION_CHARS][-60:].strip()!r}, and the other {over} "
            f"character{'' if over == 1 else 's'} ("
            f"…{whole[MAX_DESCRIPTION_CHARS:].strip()!r}) are on the transcript only. The "
            "action itself was not refused; revise the reminder if that tail was the point")
