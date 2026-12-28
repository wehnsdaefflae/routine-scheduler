"""Every action ONE model reply carried, in the order it wrote them — the list the engine runs.

A later action presupposes the earlier one, so order is what the model meant: the actions
written as TEXT come first, in text order, then the tool call — a reply's text precedes its call
on every wire. Which of them run, and where a chain stops, is `chain.py`'s; what did not run is
kept on the observation of the one that did (`unexecuted_row`) and worded by `unexecuted_note`,
so a resumed leg replays the same words.
"""

from __future__ import annotations

import json
import re
from typing import TypeGuard

from rsched.core.actionkinds import KINDS
from rsched.core.schema_guard import SchemaViolation, extract_json
from rsched.endpoints.base import Completion

from . import kindaliases
from .canon import canon
from .sidefields import FILED_FIELDS
from .validate import unwrapped

#: Fields that narrate an action rather than define it: two objects equal but for these are one
#: action written twice, which runs once with no note — telling the model a duplicate "did not
#: run" would invite it to repeat an edit.
NARRATION_FIELDS = frozenset({"say", *FILED_FIELDS})

#: A text that names an action kind but yields no readable action — the one shape in which the
#: engine cannot know what came first.
_NAMES_A_KIND = re.compile(r'"kind"\s*:\s*"(' + "|".join(KINDS) + r')"')

#: The same for a tool-call envelope, which says `tool` or `name` where an action says `kind`: it
#: carries the call's arguments, and names an action kind or is narrated. Quoted data does neither.
_NAMES_A_TOOL = re.compile(r'"(?:tool_name|tool|name)"\s*:\s*"')
_NAMES_A_KIND_AS_TOOL = re.compile(
    r'"(?:tool_name|tool|name)"\s*:\s*"(?:' + "|".join(KINDS) + r')"')
_CARRIES_ARGUMENTS = re.compile(r'"(?:parameters|arguments|tool_input|input)"\s*:')
_NARRATES = re.compile(r'"say"\s*:')

UNREADABLE_BESIDE_CALL = (
    "your reply wrote an action as text that could not be parsed, AND made an action call. "
    "A reply's actions run in order, so the engine would have run the unreadable one FIRST — "
    "and it cannot tell what it was, so it ran neither. Reply with the actions you want to run "
    "now, each as one readable JSON object.")

#: The same refusal where the reply ALSO yielded a readable action. Apart, because the two say
#: different things: here the engine could read one action and not the other, and running only
#: what it read would silently drop the rest — which is the failure this names.
UNREADABLE_BESIDE_ACTION = (
    "your reply held {good} readable action(s) AND text that names an action the engine could "
    "not parse: {quoted}. A reply's actions run IN ORDER, so running only the readable ones "
    "would drop that one silently and you would never learn it was lost. Nothing ran. Reply "
    "with every action you want to run now, each as one readable JSON object.")

#: How much of the unreadable text the refusal quotes back: enough to find it in your own reply,
#: never so much that the refusal is itself unreadable.
UNREADABLE_QUOTE_CHARS = 160

_DECODER = json.JSONDecoder(strict=False)   # tolerant of raw newlines inside strings, like
                                            # schema_guard.loads_tolerant


def _is_action(obj: object) -> TypeGuard[dict]:
    """A `kind` the enum lacks still makes an action when it is an accepted spelling or is
    narrated: skipped here it would vanish, while the checks run the one and refuse the other by
    name. Any other object is data the text quotes.
    """
    if not isinstance(obj, dict) or not isinstance(kind := obj.get("kind"), str):
        return False
    return (kind in KINDS or kindaliases.rewrite(obj) is not None
            or isinstance(obj.get("say"), str))


def _action_in(obj: object) -> dict | None:
    """The action `obj` is, or holds in a tool-call envelope the checks would unwrap; else None.
    Data often has a `name` or a `tool`, so an envelope with no inner object must be narrated.
    """
    if not isinstance(obj, dict) or "kind" in obj:
        return obj if _is_action(obj) else None
    inner = unwrapped(obj)
    enclosed = any(isinstance(v, dict) for v in obj.values())
    held = _is_action(inner) and (enclosed or isinstance(inner.get("say"), str))
    return inner if held else None


def _split(text: str) -> tuple[list[object], str]:
    """The JSON objects `text` holds, in order, and what is left of it without them. Every top-level
    `{` is tried and each object read is skipped past, so an action quoted inside another action's
    string (a `content` holding JSON) is never counted as a second one.
    """
    found: list[object] = []
    rest: list[str] = []
    pos = kept = 0
    while (start := text.find("{", pos)) != -1:
        try:
            obj, end = _DECODER.raw_decode(text, start)
        except json.JSONDecodeError:
            pos = start + 1
            continue
        found.append(obj)
        rest.append(text[kept:start])
        pos = kept = end
    return found, " ".join([*rest, text[kept:]])


def written_actions(text: str) -> list[dict]:
    """The action objects a reply's TEXT carries, in order: every JSON object that is an action or
    an envelope holding one (`_action_in`).
    """
    return [action for obj in _split(text)[0] if (action := _action_in(obj)) is not None]


def _names_an_unread_action(text: str) -> bool:
    """Does a text no action was read from still name one? An envelope is looked for only in what
    could not be read as JSON: a readable object `_action_in` turned down is quoted data.
    """
    if _NAMES_A_KIND.search(text):
        return True
    return _leftover_names_an_action(_split(text)[1])


def _leftover_names_an_action(rest: str) -> bool:
    """The same question asked of the LEFTOVER alone — what `_split` could not read as JSON.

    This is the form to use when the reply DID yield readable actions: their own `"kind"` is in
    the text, so searching the whole of it would answer yes for every chained reply and refuse
    them all. Only what no object was read from can be an action that went unread.
    """
    if _NAMES_A_KIND.search(rest):
        return True
    narrated, arguments = _NARRATES.search(rest), _CARRIES_ARGUMENTS.search(rest)
    return bool((_NAMES_A_KIND_AS_TOOL.search(rest) and (narrated or arguments))
                or (_NAMES_A_TOOL.search(rest) and narrated and arguments))


def _unreadable_quote(text: str) -> str:
    """The part of `text` the refusal quotes back: the leftover `_split` could not read, from
    its first `{` on, bounded.

    From the brace, because that is where the author's eye goes in their own reply — the prose
    before it is narration they wrote on purpose. "" never happens on this path (the caller
    asked `_names_an_unread_action` first), but an empty leftover degrades to the whole text
    rather than to a refusal that quotes nothing.
    """
    rest = _split(text)[1].strip()
    if not rest:
        rest = text.strip()
    start = rest.find("{")
    return repr(rest[start if start != -1 else 0:][:UNREADABLE_QUOTE_CHARS])


def _defining(action: dict) -> dict:
    return {k: v for k, v in unwrapped(action).items() if k not in NARRATION_FIELDS}


def _distinct(actions: list[dict]) -> list[dict]:
    """`actions` with each one that repeats an earlier one (narration aside) removed."""
    kept: list[dict] = []
    for action in actions:
        if all(_defining(action) != _defining(k) for k in kept):
            kept.append(action)
    return kept


def reply_actions(completion: Completion) -> list[dict]:
    """Every distinct action `completion` carried, in reply order — never empty. The engine
    runs element 0; the rest are reported back unexecuted.

    A text-only reply that carries no action falls back to `extract_json`: the checks name what
    is wrong with the object it holds, and a reply without one raises SchemaViolation.
    """
    text = completion.text or ""
    written = written_actions(text)
    # A readable action beside an unreadable envelope: the leftover is dropped by everything
    # downstream (`unexecuted_note` reports only what was READ), so the run would believe its
    # whole reply was seen. Refuse instead, naming what was lost. Checked for BOTH channels —
    # a text-only reply chains as readily as one with a call — and asked of the LEFTOVER
    # alone, since the readable actions' own `"kind"` is in the text and searching the whole
    # of it would refuse every chained reply.
    if written and _leftover_names_an_action(_split(text)[1]):
        raise SchemaViolation([UNREADABLE_BESIDE_ACTION.format(
            good=len(written), quoted=_unreadable_quote(text))])
    if completion.parsed is None:
        return _distinct(written) if written else [extract_json(text)]
    if not written and _names_an_unread_action(text):
        try:
            action = _action_in(extract_json(text))
        except SchemaViolation:
            action = None
        if action is None:
            raise SchemaViolation([UNREADABLE_BESIDE_CALL])
        written = [action]
    # `parsed_rest` is the calls a reply carried after its first — a reply that chains as
    # CALLS rather than as text. Empty for every reply with one call or none.
    # Whatever their kind: a call is an action by its channel.
    return _distinct([*written, completion.parsed, *completion.parsed_rest])


#: How much of an unexecuted action the run is shown again: enough to recognise it and re-emit it,
#: never its payload (a write's content is in the run's own reply, one message up).
ROW_CHARS = 200


def unexecuted_row(action: dict) -> dict:
    """What an observation keeps of an action that did not run: its canonical line and its say."""
    return {"action": canon(action)[:ROW_CHARS], "say": str(action.get("say") or "")[:ROW_CHARS]}


def unexecuted_note(rows: list[dict] | None, because: str = "") -> str:
    """The tail an observation carries when its reply held more actions than the engine ran;
    "" when it ran them all. Names each by its canonical line and its own say — the say is the
    part that claimed an effect, so it is the part the run has to see did not happen.

    `because` is the chain's own stop reason (engine/actions/chain.py); saying it keeps the note
    from teaching a run that only one action per reply ever runs.
    """
    if not rows:
        return ""
    others = len(rows)
    lines = "\n".join(f"- {r.get('action', '?')}"
                      + (f' — it said: "{r["say"]}"' if r.get("say") else "")
                      for r in rows)
    they, it = ("it", "it") if others == 1 else ("they", "one of them")
    reason = f" {because.rstrip('.')}." if because else ""
    return (f"\n\n[NOT EXECUTED: your reply carried {others + 1} actions and the engine stopped "
            f"after the one whose result is above —{reason or ' it ran no further.'} "
            f"{'The last one' if others == 1 else f'The remaining {others}'} did NOT run, and "
            f"nothing {they} assumed has happened:\n{lines}\n"
            f"If you still want {it}, emit it again now that you have this result.]")
