"""LOSSLESS re-encodings of command output — each one a transform AND its exact inverse.

A compressor that may lose data cannot be trusted with an agent's evidence, so every encoding
here comes with the function that undoes it, and `compress` returns a candidate only when
`decode(encode(x)) == x` BYTE FOR BYTE (JSON: value for value). A shape no encoder recognises
returns None and the output goes through as it was.
What an encoding removes is repetition, in a layout a model reads as easily as the original.
"""

from __future__ import annotations

import json
import re

#: One `path:line:text` hit (`-` for a context line's second separator).
GREP_LINE = re.compile(r"^(?P<path>[^\s:][^:\n]*?):(?P<line>\d+)(?P<sep>[:-])(?P<rest>.*)$")
#: Marks a heading: the path or folder the lines below it belong to.
HEAD = "== "
#: Marks a line kept as printed.
RAW = "~ "


# ------------------------------------------------------------------------------ grep hits


def encode_grep(text: str) -> str | None:
    """`path:line:text` hits, every path written ONCE as a heading over its hits; None when most
    lines are not hits.
    """
    lines = text.split("\n")
    hits = [GREP_LINE.match(ln) for ln in lines]
    matched = sum(1 for h in hits if h)
    if matched < 5 or matched < 0.6 * len([ln for ln in lines if ln]):
        return None
    out: list[str] = []
    current = None
    for line, hit in zip(lines, hits, strict=True):
        if hit:
            if hit["path"] != current:
                out.append(HEAD + hit["path"])
                current = hit["path"]
            out.append(f"{hit['line']}{hit['sep']}{hit['rest']}")
        else:
            out.append(RAW + line)
            current = None
    return "\n".join(out)


def decode_grep(text: str) -> str:
    """The inverse of `encode_grep`."""
    out: list[str] = []
    current = None
    for line in text.split("\n"):
        if line.startswith(HEAD):
            current = line[len(HEAD):]
        elif line.startswith(RAW):
            out.append(line[len(RAW):])
            current = None
        else:
            m = re.match(r"^(\d+)([:-])(.*)$", line)
            if current is None or m is None:
                raise ValueError("not a grep encoding")
            out.append(f"{current}:{m[1]}{m[2]}{m[3]}")
    return "\n".join(out)


# ------------------------------------------------------------------------------ path listings


def encode_paths(text: str) -> str | None:
    """A one-path-per-line listing, every folder written once over the names inside it; None
    when most lines are not paths.
    """
    lines = text.split("\n")
    body = [ln for ln in lines if ln]
    if len(body) < 10 or any(" " in ln.strip("/") and "/" not in ln for ln in body):
        return None
    if sum(1 for ln in body if "/" in ln and not ln.startswith(HEAD)
           and not ln.startswith(RAW)) < 0.8 * len(body):
        return None
    out: list[str] = []
    current = None
    for line in lines:
        head, sep, name = line.rpartition("/")
        if sep and name and not line.startswith((HEAD, RAW)):
            if head != current:
                out.append(HEAD + head + "/")
                current = head
            out.append(name)
        else:
            out.append(RAW + line)
            current = None
    return "\n".join(out)


def decode_paths(text: str) -> str:
    """The inverse of `encode_paths`."""
    out: list[str] = []
    current = None
    for line in text.split("\n"):
        if line.startswith(HEAD):
            current = line[len(HEAD):-1]
        elif line.startswith(RAW):
            out.append(line[len(RAW):])
            current = None
        elif current is None:
            raise ValueError("not a path encoding")
        else:
            out.append(f"{current}/{line}")
    return "\n".join(out)


# ------------------------------------------------------------------------------ json

#: The key an array of same-keyed objects is written under.
TABLE = "$table"


def _tabulate(value: object) -> object:
    if isinstance(value, list):
        rows = [_tabulate(v) for v in value]
        dicts = [r for r in rows if isinstance(r, dict) and r]
        if (len(rows) >= 4 and len(dicts) == len(rows)
                and all(list(r) == list(dicts[0]) for r in dicts)
                and all(not isinstance(v, (dict, list)) for r in dicts for v in r.values())):
            cols = list(dicts[0])
            return {TABLE: {"cols": cols, "rows": [[r[c] for c in cols] for r in dicts]}}
        return rows
    if isinstance(value, dict):
        return {k: _tabulate(v) for k, v in value.items()}
    return value


def _untabulate(value: object) -> object:
    if isinstance(value, dict):
        if set(value) == {TABLE} and isinstance(value[TABLE], dict):
            spec = value[TABLE]
            return [dict(zip(spec["cols"], row, strict=True)) for row in spec["rows"]]
        return {k: _untabulate(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_untabulate(v) for v in value]
    return value


def encode_json(text: str) -> tuple[str, bool] | None:
    """(encoded, tabulated) — minified, and every array of same-keyed flat objects written as one
    `{"$table": {"cols": […], "rows": […]}}` when that is shorter and the payload does not
    already use the table key, which would make the encoding ambiguous.
    """
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, (dict, list)):
        return None
    minified = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    if f'"{TABLE}"' in text:
        return minified, False
    tabled = json.dumps(_tabulate(value), separators=(",", ":"), ensure_ascii=False)
    return (tabled, True) if len(tabled) < len(minified) else (minified, False)


def decode_json(text: str, tabulated: bool) -> object:
    """The value `encode_json` was given."""
    value = json.loads(text)
    return _untabulate(value) if tabulated else value


#: Encoding kind -> the line above the encoded text that tells the model how to read it.
LABELS = {
    "grep": ("[search hits grouped by file: each `== path` heading is followed by that "
             "file's `line:text` hits; `~ ` marks a line kept as printed; nothing removed]"),
    "paths": ("[paths grouped by folder: each `== folder/` heading is followed by the names "
              "inside it; `~ ` marks a line kept as printed; nothing removed]"),
    "json": "[minified JSON; nothing removed; read full output for original text]",
    "json-table": ('[minified JSON; each {"$table": {cols, rows}} is an array of objects '
                   "with those keys, one row per object; nothing removed]"),
}


# ------------------------------------------------------------------------------ verified


def _verified_json(text: str) -> object:
    """`text` parsed for an exact comparison: numbers keep their spelling, because Python
    equality conflates true/1/1.0 and rounds decimals; duplicate keys and NaN/Infinity raise.
    """
    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def reject_constant(_):
        raise ValueError("non-standard JSON number")

    return json.loads(text, object_pairs_hook=object_pairs,
                      parse_int=lambda value: ("number", value),
                      parse_float=lambda value: ("number", value),
                      parse_constant=reject_constant)


def compress(text: str) -> tuple[str, str] | None:
    """`(kind, encoded)` for the first encoding that recognises this output, `kind` naming its
    entry in `LABELS`; None when none does. Raises ValueError when the encoding does not decode
    back to exactly `text`: the inverse is the proof, so a wrong candidate is never returned.
    """
    if (found := encode_json(text)) is not None:
        encoded, tabulated = found
        _verified_json(encoded)   # the text the model reads must itself be unambiguous JSON
        back = json.dumps(decode_json(encoded, tabulated), ensure_ascii=False)
        if _verified_json(back) != _verified_json(text):
            raise ValueError("JSON encoding changed content")
        return ("json-table" if tabulated else "json"), encoded
    for kind, encode, decode in (("grep", encode_grep, decode_grep),
                                 ("paths", encode_paths, decode_paths)):
        candidate = encode(text)
        if candidate is not None:
            if decode(candidate) != text:
                raise ValueError(f"{kind} encoding is not exact")
            return kind, candidate
    return None
