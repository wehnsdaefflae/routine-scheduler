"""From a model's reply to a schema-valid object: tolerant JSON extraction, JSON-Schema
validation, and the correction the model reads when either fails.

Whatever native schema mode an endpoint offers, the reply still passes through here, so a
caller gets either a validated object or problem lines a model can act on.
"""

from __future__ import annotations

import json
import re
from typing import Any

import jsonschema

_FENCE_RE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL)


class SchemaViolation(Exception):  # noqa: N818 — schema-retry control signal, not an error
    """A reply could not be turned into a schema-valid object. `problems` holds the
    model-readable lines for the retry prompt.
    """

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def loads_tolerant(text: str) -> Any:
    """`json.loads` for model-authored JSON: `strict=False` accepts raw control characters
    (unescaped newlines and tabs) inside strings, a common weak-model slip.
    """
    return json.loads(text, strict=False)


def extract_json(text: str) -> dict:
    """The one JSON object in a model reply, tolerating code fences and surrounding prose.
    Raises SchemaViolation if nothing parses.
    """
    text = text.strip()
    candidates: list[str] = []
    try:
        loads_tolerant(text)
        candidates.append(text)
    except json.JSONDecodeError:
        candidates.extend(m.group(1).strip() for m in _FENCE_RE.finditer(text))
        start = text.find("{")
        if start != -1:
            # widest brace span first, then narrow from the right
            end = text.rfind("}")
            while end > start:
                candidates.append(text[start : end + 1])
                end = text.rfind("}", start, end)
    for cand in candidates:
        try:
            obj = loads_tolerant(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    raise SchemaViolation(["reply did not contain a parseable JSON object"])


def validate(obj: dict, schema: dict) -> list[str]:
    """Model-readable problem lines for `obj` against a JSON Schema — empty when valid."""
    validator = jsonschema.Draft202012Validator(schema)
    problems = []
    for err in sorted(validator.iter_errors(obj), key=lambda e: list(e.absolute_path)):
        where = ".".join(str(p) for p in err.absolute_path) or "(root)"
        problems.append(f"{where}: {err.message}")
    return problems


def parse_reply(text: str, schema: dict) -> dict:
    """Extract, then validate: the object, or SchemaViolation carrying everything wrong."""
    obj = extract_json(text)
    problems = validate(obj, schema)
    if problems:
        raise SchemaViolation(problems)
    return obj


def retry_message(problems: list[str], *, example: dict | None = None,
                  repeated: bool = False, diagnosis: str = "",
                  help_text: str = "", recalled: str = "") -> str:
    """The correction the model reads after an invalid action.

    `diagnosis` names what is wrong with the OBJECT when the schema's problem lines cannot: a
    whole-object field shift leaves most of an action schema-valid, so the listed problems
    describe whichever field happened to carry a constraint. `help_text` says what the named
    field is, in the contract's own words; `recalled` says this run earned the identical
    rejection before, and at which turn. All three go BEFORE the closing contract line, which
    stays the message's last line.
    """
    lines = "\n".join(f"- {p}" for p in problems)
    parts = ["Your previous reply was not a valid action:", lines]
    if diagnosis:
        parts.append(diagnosis)
    if help_text:
        parts.append(help_text)
    if recalled:
        parts.append(recalled)
    if repeated:
        parts.append("You returned the SAME invalid action again — do not repeat it; "
                     "fix the problems listed above.")
    if example:
        parts.append(f"A valid kind={example.get('kind')} action has exactly this shape "
                     "(no other top-level fields):\n"
                     + json.dumps(example, ensure_ascii=False))
    parts.append("Reply again with ONLY one JSON object matching the action schema — "
                 "no prose outside the JSON.")
    return "\n".join(parts)
