"""`finish`'s optional-field GRAMMAR: `final`'s type, and `attention` — the run's MARK on what
the operator must hear that nothing records (D289).

The attention read model (`readmodels/attention.py`) DERIVES four of the operator's seven
classes from what the engine already records, and can only READ the other three — (c) a
message sent or received, (f) a change of method or strategy, (g) a confirmed dead end — from
what the run itself declares. This is that declaration's grammar: a list of `{class, text,
detail}`, judged at the action seam by the same rule the read model applies on read, so a mark
in a derived class is REFUSED in the observation rather than silently dropped later.

`detail` holds the content itself, because every row must be readable without opening
anything else; an id alone is the failure this exists to prevent.
"""

from __future__ import annotations

#: The attention classes nothing the engine records can show, so the only ones a run may mark.
MARKED = ("c", "f", "g")

#: At most this many marks per finish — the block is a lead, never a second summary.
MAX_MARKS = 8

ATTENTION_FIELD = {
    "type": "array", "maxItems": MAX_MARKS,
    "items": {"type": "object", "additionalProperties": False, "properties": {
        "class": {"type": "string", "enum": list(MARKED)},
        "text": {"type": "string"},
        "detail": {"type": "string"}}},
    "description": "finish: OPTIONAL — what the operator must hear no record shows: "
                   "c = a message sent/received, f = a method or strategy change, g = a "
                   "confirmed dead end; `text` what happened, `detail` the content, not an id",
}


def field_problems(obj: dict) -> list[str]:
    """Why this finish's optional fields cannot stand, one sentence per fault."""
    out = []
    if "final" in obj and not isinstance(obj["final"], bool):
        out.append("kind=finish: 'final' is true or false — is this reply final?")
    return out + attention_problems(obj.get("attention"))


def attention_problems(value: object) -> list[str]:
    """Why this `attention` cannot be filed, one sentence per entry at fault."""
    if value is None:
        return []
    if not isinstance(value, list):
        return ["kind=finish: 'attention' is a list of {class, text, detail}"]
    out = []
    for n, entry in enumerate(value[:MAX_MARKS + 1], 1):
        if n > MAX_MARKS:
            out.append(f"kind=finish: at most {MAX_MARKS} 'attention' marks — the rest "
                       "belongs in the summary")
            break
        cls = entry.get("class") if isinstance(entry, dict) else None
        if cls not in MARKED:
            out.append(f"kind=finish: attention[{n}].class is one of {', '.join(MARKED)} — "
                       "the engine records goals, events, blocks and asks itself, so a run "
                       "marks only a message, a pivot or a dead end")
        elif not str(entry.get("text") or "").strip():
            out.append(f"kind=finish: attention[{n}] needs its 'text' — what happened")
    return out


def normalize(value: object) -> list[dict]:
    """The marks as `status.json` keeps them: `{class, id, text, detail}`, ids per class."""
    out: list[dict] = []
    for entry in value if isinstance(value, list) else []:
        if isinstance(entry, dict) and entry.get("class") in MARKED and entry.get("text"):
            cls = str(entry["class"])
            nth = sum(1 for m in out if m["class"] == cls) + 1
            out.append({"class": cls, "id": f"{cls}{nth}", "text": str(entry["text"]).strip(),
                        "detail": str(entry.get("detail") or "").strip()})
    return out
