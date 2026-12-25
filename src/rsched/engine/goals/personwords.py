"""What the PERSON wrote to a run, and whether a quote is in it — the grounding of every goal.

Only a person counts: never a report, a machine channel, an engine note or the recipe. A reply that
is a bare numbered PICK (`1.`, `2`, `3)`) stands for the words of the choice it picked, because the
console renders an options question as numbered picks. That weakens nothing: a number resolves only
to a choice of that number which was really offered and really picked in this run.
"""

from __future__ import annotations

import re

from rsched.messages import channels

#: The shortest stretch of the person's words a quote may be: below this nearly anything matches.
QUOTE_MIN = 3
#: Quotation marks of every kind, dropped on both sides before a quote is looked for: the
#: person typed one kind, the model quoting them often another, and neither is a word.
_QUOTES = str.maketrans(dict.fromkeys("'\"‘’‚‛“”„‟«»"))
_ELLIPSIS = re.compile(r"\s*(?:…|\.\.\.)\s*")

#: A fenced block's delimiter — numbers inside a code snippet are not choices.
_FENCE = re.compile(r"^\s*(?:```|~~~)")
#: One numbered choice in a question's prose, as Markdown defines a list item.
_CHOICE = re.compile(r"^ {0,3}(\d{1,2})[.)]\s+(\S.*)$")
#: A BARE pick: the whole text is a choice number and nothing else.
_PICK = re.compile(r"^(\d{1,2})\s*[.)]?$")


# ── what they wrote ───────────────────────────────────────────────────────────────────────────

def person_texts(events: list[dict], *, opening: str = "", brief: str = "") -> list[str]:
    """Everything the person wrote to this run, in the order it arrived: the operator's brief,
    then a conversation's `opening` message, then every message and answer. A routine's
    instruction is its recipe's, so it is never passed as an opening.

    A pick's choice is appended to the answer's OWN text, so every index is one thing they wrote.
    """
    out = [t for t in (brief, opening) if t]
    asked = _questions(events)
    for ev in events:
        if text := _person_spoke(ev):
            chose = _chosen(ev, asked)
            out.append(f"{text}\n{chose}" if chose else text)
    return out


def _person_spoke(ev: dict) -> str:
    """The text of an event in which the PERSON spoke — "" for anything else: an engine note, a
    slash command (an action, not prose), a report or any other machine channel.
    """
    p = ev.get("payload") or {}
    text = str(p.get("text") or "").strip()
    if ev.get("type") == "answer":
        return text
    if ev.get("type") != "user_injection" or not text:
        return ""
    if p.get("source") == "engine" or p.get("command") or p.get("report"):
        return ""
    return text if channels.user_authored(str(p.get("via") or "")) else ""


# ── is a quote in it ──────────────────────────────────────────────────────────────────────────

def heard_at(quote: str, texts: list[str], *, after: int = -1) -> int | None:
    """The index of the first person text later than `after` that holds every fragment of
    `quote`, or None — the whole grounding check.
    """
    parts = _fragments(quote)
    if not parts:
        return None
    for i, text in enumerate(texts):
        if i > after and all(p in _norm(text) for p in parts):
            return i
    return None


def _norm(text: str) -> str:
    return " ".join(str(text).translate(_QUOTES).casefold().split())


def _fragments(quote: str) -> list[str]:
    """The pieces a quote is made of: a model joins excerpts with an ellipsis and wraps them in
    quotation marks, and neither is part of what the person wrote.
    """
    parts = _ELLIPSIS.split(_norm(quote))
    return [f for p in parts if len(f := p.strip(" \"'.,;:!?")) >= QUOTE_MIN]


# ── numbered picks ────────────────────────────────────────────────────────────────────────────

def quoted_choice(quote: str, events: list[dict]) -> str:
    """The words a bare numbered QUOTE means: the choice the person picked by that number this
    run, the LATEST when two questions got the same number — or "" for a quote that is not a
    bare pick, or names a number they never picked.
    """
    n = _pick(quote)
    if n is None:
        return ""
    asked = _questions(events)
    for ev in reversed(events):
        if _pick((ev.get("payload") or {}).get("text") or "") == n and (c := _chosen(ev, asked)):
            return c
    return ""


def _pick(text: str) -> int | None:
    """The choice number this text is, or None when it is not a bare pick."""
    m = _PICK.match(str(text).strip())
    return int(m[1]) if m else None


def _questions(events: list[dict]) -> dict[str, dict]:
    """Every question this run asked, by qid."""
    return {str(p.get("qid") or ""): p
            for ev in events if ev.get("type") == "question" and (p := ev.get("payload") or {})}


def _chosen(ev: dict, asked: dict[str, dict]) -> str:
    """The words of the choice this ANSWER event picked by number — "" when its text is not a
    bare pick, or no choice of that number was offered.
    """
    if ev.get("type") != "answer":
        return ""
    payload = ev.get("payload") or {}
    n = _pick(payload.get("text") or "")
    if n is None:
        return ""
    # A DEFERRED answer carries its question on the answer event itself: the asking happened in
    # an earlier run, so there is no `question` event to match on.
    q = asked.get(str(payload.get("qid") or "")) or {}
    question = str(q.get("question") or payload.get("question") or "")
    options = [str(o) for o in (q.get("options") or payload.get("options") or [])]
    return _choices(question, options).get(n, "")


def _choices(question: str, options: list[str]) -> dict[int, str]:
    """What each number offered: the `options` the question carried, else the numbered list in
    its prose. A number the prose uses TWICE with different words is dropped, never guessed.
    """
    if options:
        return {n: text for n, o in enumerate(options, 1) if (text := str(o).strip())}
    found: dict[int, str] = {}
    ambiguous: set[int] = set()
    fenced = False
    for line in str(question).splitlines():
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if fenced or (m := _CHOICE.match(line)) is None:
            continue
        n, body = int(m[1]), m[2].strip()
        if found.setdefault(n, body) != body:
            ambiguous.add(n)
    return {n: body for n, body in found.items() if n not in ambiguous}
