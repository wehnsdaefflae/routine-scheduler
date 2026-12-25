"""An action kind that IS a util call — `kind: websearch` / `kind: code_search`, the spellings
callers already reach for, rewritten into the util action they mean.

An alias is a spelling, not a second front door: `rewrite` runs inside `normalize_action`, ahead
of the schema validator, the capability layer and the secret gate, so what runs, is recorded and
is counted is the ordinary util call. The spelling stays measurable as the `spelled` mark of the
landed event (`eventmarks`). An alias with no derivable payload is returned unchanged, so the
validator refuses it within the free schema retry instead of running an empty query.
"""

from __future__ import annotations

from . import eventmarks

#: alias kind → the util it is a spelling of. The kind is the KEY: it is what the enum carries,
#: what a wire grammar is built from, and what a prose bullet is written for.
ALIAS_KINDS: dict[str, str] = {
    "websearch": "websearch",
    "code_search": "code-search",
}

#: Every spelling the rewrite answers to → the util. No action kind may contain a hyphen (it is
#: the discriminator for a util name written as a kind), but the rewrite precedes the enum, so
#: the hyphenated form is accepted anyway.
SPELLINGS: dict[str, str] = {**ALIAS_KINDS, "code-search": "code-search"}
#: util → the alias kind spelling it, so the hyphenated form is counted under its kind.
_KIND_OF: dict[str, str] = {util: kind for kind, util in ALIAS_KINDS.items()}

#: The event key naming the alias kind a util call was written as.
SPELLED_KEY = "spelled"

#: Fields a model puts the payload in. `args` is the real one; the rest are undeclared by the
#: action schema and stripped by normalisation, so they must be read here.
_PAYLOAD_FIELDS = ("args", "query", "pattern", "prompt", "command", "name")


def _payload(obj: dict) -> list[str] | None:
    """The util arguments this alias action carries, or None when it carries none — a decision:
    an empty call costs a turn, a refused one costs none.
    """
    for field in _PAYLOAD_FIELDS:
        val = obj.get(field)
        if isinstance(val, str) and val.strip():
            return [val]
        if isinstance(val, list):
            items = [str(v) for v in val if str(v).strip()]
            if items:
                return items
    return None


def rewrite(obj: dict) -> dict | None:
    """`obj` as the util action it spells, or None for every ordinary action and for an alias
    that carries no payload.
    """
    util = SPELLINGS.get(str(obj.get("kind") or ""))
    if util is None:
        return None
    args = _payload(obj)
    if args is None:
        return None
    out = {k: v for k, v in obj.items() if k not in _PAYLOAD_FIELDS}
    out["kind"] = "util"
    out["name"] = util
    out["args"] = args
    return out


def spelled_kind(obj: dict) -> str | None:
    """The alias KIND `obj` was written as when `rewrite` turns it into a util call, else None."""
    return _KIND_OF[SPELLINGS[str(obj["kind"])]] if rewrite(obj) is not None else None


def stamp(action: dict, written: dict) -> dict:
    """`action` — the normalized call — marked with the alias kind `written` spelled it as, or
    unchanged when the model wrote no alias.
    """
    spelled = spelled_kind(written)
    return action if spelled is None else eventmarks.mark(action, **{SPELLED_KEY: spelled})
