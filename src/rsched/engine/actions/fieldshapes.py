"""A field written in an EVIDENTLY-INTENDED shape, put into its one canonical shape before the
validator judges it — so the storage never sees a second convention.

Every repair is LOSSLESS: the canonical value says exactly what the written one did, and nothing
is guessed. A shape that would need a guess is left as written, for the validator to refuse with
the reason. Called from `normalize_action`, the seam that already strips grammar debris.
"""

from __future__ import annotations

import json
import re

from rsched.engine.finish import accounting
from rsched.engine.memory.index import is_index_name
from rsched.reminders.store import ID_RE, LABELS

from .actionschema import ACTION_SCHEMA

_INTEGERS = frozenset(k for k, v in ACTION_SCHEMA["properties"].items()
                      if isinstance(v, dict) and v.get("type") == "integer")
_NUMERIC = re.compile(r"^-?\d+$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ID_LISTS = ("supersedes", "settles")
#: Keys a label arrives under that are not `label` (`disposition` only with a LABEL value).
_LABEL_KEYS = ("verdict", "outcome", "feedback", "result", "disposition")


def canonical(action: dict) -> dict:
    """`action` with every evidently-intended shape put into its canonical one."""
    out = dict(action)
    # a memory note named `X.md` — how `.memory/INDEX.md` lists every note — is note `X`
    if out.get("kind") in ("memory_read", "memory_write"):
        name = out.get("name")
        if isinstance(name, str) and name.lower().endswith(".md") and not is_index_name(name):
            out["name"] = name[:-3]
    # an integer field written as a numeric string is that integer
    for key in _INTEGERS & out.keys():
        if isinstance(out[key], str) and _NUMERIC.match(out[key].strip()):
            out[key] = int(out[key])
    # ONE report id given as a string is the one-element list
    for key in _ID_LISTS:
        if isinstance(out.get(key), str) and out[key].strip():
            out[key] = [out[key]]
    # `verified` given a bare date is the run attesting its own check on that date
    if isinstance(out.get("verified"), str) and _DATE.match(out["verified"].strip()):
        out["verified"] = {"by": "run", "at": out["verified"].strip()}
    # a `remind` with no `op` and no `id` can only be an add
    remind = out.get("remind")
    if isinstance(remind, dict) and not remind.get("op") and not remind.get("id"):
        out["remind"] = {**remind, "op": "add"}
    if "remind_feedback" in out:
        out["remind_feedback"] = _feedback(out["remind_feedback"])
    if "accounting" in out:
        out["accounting"] = _entries(out["accounting"])
    return out


def _entries(written: object) -> object:
    """A finish `accounting` written as ONE string — the entries newline-separated, a single
    entry, or the list's own JSON — as the list it spells, or as written.

    Lossless only because `accounting.parse` is the judge: every part must parse as a complete
    entry on its own. One part that does not means a newline sits inside an account clause,
    where a split would invent boundaries — so the field stays refused and the run is told the
    shape.
    """
    if not isinstance(written, str) or not written.strip():
        return written
    text = written.strip()
    if text.startswith("["):
        try:
            loaded = json.loads(text)
        except ValueError:
            return written
        return loaded if isinstance(loaded, list) and _all_parse(loaded) else written
    parts = [line.strip() for line in text.splitlines() if line.strip()]
    return parts if parts and _all_parse(parts) else written


def _all_parse(parts: list) -> bool:
    """Every part is one complete accounting entry, judged by the parser that reads them."""
    return all(isinstance(p, str) and accounting.parse([p]) for p in parts)


def _is_hook_id(key: object) -> bool:
    """A reminder id, or a rule assist's `<rule>/<id>` key."""
    return isinstance(key, str) and (bool(ID_RE.match(key)) or "/" in key)


def _feedback(fb: object) -> object:
    """A `remind_feedback` label as `{id, label[, disposition]}` — from `{<id>: <label>}`, or
    with its label under another key — else as written.

    The field takes one entry or a list of them (several reminders can fire on one turn), so
    each ENTRY of a list is repaired on its own. A one-element list collapses to the object: the
    two spell the same thing, and the storage sees one convention.
    """
    if isinstance(fb, list):
        if len(fb) == 1:
            fb = fb[0]
        else:
            return [_feedback(entry) for entry in fb]
    if not isinstance(fb, dict):
        return fb
    if "id" not in fb and len(fb) == 1:
        (key, value), = fb.items()
        if _is_hook_id(key) and value in LABELS:
            return {"id": key, "label": value}
        return fb
    if "label" not in fb:
        found = [k for k in _LABEL_KEYS if fb.get(k) in LABELS]
        if len(found) == 1:
            fb = {**{k: v for k, v in fb.items() if k != found[0]}, "label": fb[found[0]]}
    if fb.get("id") and fb.get("label") in LABELS:
        fb = {k: v for k, v in fb.items() if k in ("id", "label", "disposition")}
    return fb
