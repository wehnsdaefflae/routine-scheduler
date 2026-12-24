"""Verb-scoped secrets: `secrets: NAME@verb` injects NAME only while that verb runs, so a
verb-dispatched util's credentials are not the union of all its verbs' needs. The verb
VOCABULARY is the util's own `usage:` block, and the RUNNING verb is argv's first token when
that token is in the vocabulary — nothing later in argv is read, so a flag's value can never
name a verb. When no verb can be determined, every verb-bound secret is WITHHELD, and the
scope is read over the whole call tree, or `calls:` would be a second door around it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from . import calltree, library
from .header import parse_header

#: `gu <util> <verb>` inside a usage block; the verb is the capture group. The util's name is
#: not pinned: a usage block shows its own invocations.
_USAGE_VERB_RE = re.compile(r"\bgu\s+[a-z0-9][a-z0-9-]*\s+([a-z][a-z0-9-]*)")


def declared_verbs(src: str) -> tuple[str, ...]:
    """The verb vocabulary a util's `usage:` BLOCK declares, in the order its author listed
    them; empty for a util with no verbs. The block is the surface every discovery path shows
    a caller, so a verb its author did not list is one nobody can call on purpose.
    """
    out: list[str] = []
    for line in parse_header(src)["usage"].splitlines():
        m = _USAGE_VERB_RE.search(line)
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return tuple(out)


def running_verb(src: str, args: Sequence[str]) -> str | None:
    """The verb THIS argv runs: its first token when that is in the vocabulary, else None —
    the util's default path, a flag such as `--selftest`, or an empty argv.
    """
    vocabulary = set(declared_verbs(src))
    if not vocabulary or not args:
        return None
    token = str(args[0])
    return token if token in vocabulary else None


def verb_scope(home: Path, name: str) -> dict[str, set[str]]:
    """Every verb-BOUND secret in util `name`'s call tree → the verbs it is bound to. The
    union over the tree, because a binding on a callee still governs what the caller's
    subprocess receives.
    """
    out: dict[str, set[str]] = {}
    for reached in calltree.util_needs(home, name).tree:
        src = library.read_util(home, reached)
        if src is None:
            continue
        for secret, verbs in parse_header(src)["verb_secrets"].items():
            out.setdefault(secret.upper(), set()).update(verbs)
    return out


def withheld_for_verb(home: Path, name: str,
                      args: Sequence[str]) -> tuple[list[str], str | None]:
    """`(the verb-bound secrets THIS call may not see, the verb it runs)` — an empty list and
    None when the call tree binds no secret to a verb.
    """
    scope = verb_scope(home, name)
    if not scope:
        return [], None
    verb = running_verb(library.read_util(home, name) or "", args)
    return sorted(s for s, verbs in scope.items() if verb not in verbs), verb
