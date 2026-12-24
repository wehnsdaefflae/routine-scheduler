"""What a reminder may say — the write gate's checks, shared by the engine's `remind` op
(`engine/reminders/remind.py`, inside the schema-retry cycle) and the library linter
(`lint/lint.py`), so a pattern the engine would refuse can never sit in the library looking valid.
"""

from __future__ import annotations

import re

import regex

from .reminders import DEFAULT_KIND, KINDS, REACHES

MAX_REGEX_CHARS = 200
MAX_DESCRIPTION_CHARS = 400
_WORD = re.compile(r"[a-z_]+")
_LITERAL = re.compile(r"[^.^$*+?{}\[\]\\|()]*")
#: The quantifiers that let the character before them be absent (`x?`, `x*`, `x{0,1}`).
_OPTIONAL = ("?", "*", "{")
_FORMS = ("the forms are 'util:<name> <args…>', 'script:<name> <args…>', 'shell: <command>' "
          "and '<kind> <field>=<value>'")


def kind_problem(kind: object) -> str | None:
    """Why this trigger kind may not be stored — or None when it is one of `reminders.KINDS`.

    Refused at the WRITE gate rather than defaulted silently: a hook the author believed watched
    the observation, stored as an `action` hook, would never fire and the author would never
    learn why. (The LOADER defaults instead, because a record already on disk must not be able
    to fail a run — `reminders.read_kind` says so.)
    """
    if kind in KINDS:
        return None
    return (f"remind.kind must be one of {', '.join(KINDS)} — it says WHAT the pattern is "
            f"tested against ({DEFAULT_KIND}: the canonical action string, before the action "
            "runs, the only kind that can HOLD it; result: the observation that came back; "
            "prose: this turn's `say`; turn:<moment>: that special turn)")


def regex_problem(pattern: object, kind: str = DEFAULT_KIND) -> str | None:
    """Why this pattern may not be stored — or None when it is usable.

    Checked at the WRITE gate (inside the schema-retry cycle) so a malformed pattern is
    corrected before it becomes a turn, never silently dropped afterwards.

    `kind` selects which checks apply: the canonical-form check below is about what an ACTION
    renders as, so it is meaningless for a pattern aimed at an observation or at prose — and
    applying it there would refuse `^exit 2` for naming no action kind.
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
    """A pattern anchored on a form no action renders as can never fire — the commonest way a
    reminder died (`^script name=…`, a script's args after `name=`, an edit's anchor after its
    path, `^shell:rm` where the rendering is `shell: rm`).

    Only the LITERAL lead is judged: the text after `^` up to where the pattern turns to regex
    syntax. A pattern that opens with a group, or turns to a class or a wildcard right after
    the kind (`^shell.*rm -rf`, `^util[: ]`), is the author's to aim — and it can fire, so
    refusing it would turn a working caution away. That is what judging the one character
    after the kind as if it were literal did.
    """
    from rsched.engine.actions.actionschema import KINDS

    if not pattern.startswith("^"):
        return None
    lead = _literal(pattern[1:])
    m = _WORD.match(lead)
    if not m:
        return None
    kind, rest = m[0], lead[m.end():]
    if kind not in KINDS:
        # a prefix of kind names is fine: `^write` holds write_file and write_util alike
        prefix = not rest and any(k.startswith(kind) for k in KINDS)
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

    `cap=False` leaves the LENGTH out of the judgement, for the one caller that can repair an
    over-long caution instead of refusing it: a reminder rides an action as a no-turn side
    field, so refusing the action over the rider charges exactly the turn the field exists to
    avoid. The engine clips (`clip_description`, applied at `engine/remindfields.clipped`) and
    tells the author what it cut. A RECORD already on disk is still refused by the full
    judgement — the library linter has no turn to save and no author to tell, and a caution
    stored past the cap would reach every routine that holds it.
    """
    if not isinstance(text, str) or not text.strip():
        return ("remind.description must say what the consequence IS — the caution is what "
                "the hold shows you")
    if cap and len(text) > MAX_DESCRIPTION_CHARS:
        # The refusal SHOWS the overflow — the characters past the cap, verbatim — so a reader
        # of it knows which sentence to drop rather than merely that the text is "too long"
        # (F612). It is reached by the records-on-disk caller alone; the engine clips instead.
        over = len(text) - MAX_DESCRIPTION_CHARS
        return (f"remind.description is {len(text)} characters — at most "
                f"{MAX_DESCRIPTION_CHARS}; one or two sentences. Cut {over} "
                f"character{'' if over == 1 else 's'}: everything from "
                f"…{text[MAX_DESCRIPTION_CHARS:].strip()!r} is past the cap")
    return None


def clip_description(text: object) -> str:
    """The caution as it will be STORED: itself, or its first `MAX_DESCRIPTION_CHARS`.

    The cap stands — a hold shows its caution in a scarce moment and an essay there is worse
    than a sentence — but the author keeps the turn the rider was riding on. `clip_notice` is
    the other half: a clip the author is not told about would leave a caution it believes it
    wrote and a different one in the store.
    """
    return str(text or "")[:MAX_DESCRIPTION_CHARS]


def clip_notice(text: object) -> str:
    """What `clip_description` CUT, told to the author — "" when nothing was cut.

    The tail is quoted, as the refusal quoted it: the author learns which sentence did not
    reach the store, and may revise the reminder in the same run if that sentence mattered.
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
