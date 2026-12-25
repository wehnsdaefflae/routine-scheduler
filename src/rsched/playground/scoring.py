"""The retrieval backend the in-run layer scores with — lexical token overlap.

It is the engine's own arithmetic on purpose, not a better scorer: the stopwords-and-overlap
shape of `engine/memory/recall.py`, because what the layer is compared against must be what
runs today rather than a variant of it. Lexical only: a live turn never waits on a provider.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .stores import Condition

#: Tokens too common to carry signal — a deliberate COPY of `engine/memory/recall.py`'s list
#: (the engine sits above this package, so it cannot be imported).
#: `tests/playground/test_playground.py` fails when the two drift: a drifted copy would no longer be
#: the baseline it claims to be.
STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "from", "at", "by",
    "is", "it", "this", "that", "what", "when", "read", "file", "files", "run", "turn", "md",
    "state", "util", "write", "json", "py", "self", "new", "get", "set", "how", "was", "were",
})
MIN_TOKEN = 3


@dataclass(frozen=True)
class Hit:
    """One ranked item, as the firing log records it."""

    ident: str
    store: str
    score: float
    condition: str
    owner: str = ""
    detail: str = ""

    def as_dict(self) -> dict:
        """The hit as a firing-log row, its score rounded."""
        return {"ident": self.ident, "store": self.store, "score": round(self.score, 4),
                "condition": self.condition, "owner": self.owner, "detail": self.detail}


def tokens(text: str) -> set[str]:
    """The signal-carrying tokens of `text`: lowercase alphanumeric runs of `MIN_TOKEN` or more
    characters that are not stopwords.
    """
    return {t for t in re.split(r"[^a-z0-9]+", str(text).lower())
            if len(t) >= MIN_TOKEN and t not in STOPWORDS}


class LexicalBackend:
    """Token overlap, normalized by query size. The normalizing is what this adds to the
    engine's raw overlap count: query lengths differ widely between components (`I` is a
    clause, `O` can be a page), and an un-normalized score would favour every long query.
    """

    def rank(self, query: str, items: list[Condition], limit: int) -> list[Hit]:
        """The `limit` best items sharing a token with `query`, best first (ties by ident)."""
        q = tokens(query)
        if not q:
            return []
        out: list[Hit] = []
        for item in items:
            shared = q & tokens(item.condition)
            if not shared:
                continue
            score = len(shared) / math.sqrt(len(q))
            out.append(Hit(ident=item.ident, store=item.store, score=score,
                           condition=item.condition, owner=item.owner, detail=item.detail))
        out.sort(key=lambda h: (-h.score, h.ident))
        return out[:limit]
