"""A report's PROSE checked against its FIELDS: the ids its opening words claim to have closed
while no field disposes of them.

The sender reads its own prose and is satisfied; the recipient sees a live row it cannot close.
The check is narrow on purpose — a disposition verb beside an id, in the title or the first
sentence — so it says something the author can act on and does not fire on every report that
merely discusses the ledger. The filing warning and the settled-ledger reader share it.
"""

from __future__ import annotations

import re
from collections.abc import Collection

#: A DISPOSITION VERB: what distinguishes "closing R2313" from "R2313 is why I am writing".
_VERB = re.compile(r"\b(?:clos(?:e|es|ed|ing)|settl(?:e|es|ed|ing)|dispos(?:e|es|ed|ing))\b",
                   re.IGNORECASE)
#: The slack between the verb and the id it governs, either side — wide enough for "Disposing
#: of R12 and R13" or "R2313 is closed by this", short enough that both belong to one clause.
_SLACK = 40
_ID = re.compile(r"\bR\d+\b")


def opening_sentence(text: str) -> str:
    """The first sentence of `text` — where a report states what it is doing. The body argues
    about rows for paragraphs, and reading all of it would flag its evidence.
    """
    return re.split(r"(?<=[.!?])\s|\n", (text or "").strip(), maxsplit=1)[0]


def undisposed_claims(*, title: str, detail: str, disposed: Collection[str]) -> list[str]:
    """Report ids this report's OPENING WORDS claim to have closed while no field disposes of
    them, in the order they are claimed.

    `disposed` is every id the same report really disposes of (`answers`, `settles`,
    `supersedes`), compared case-insensitively.
    """
    done = {str(i).strip().upper() for i in (disposed or ())}
    out: list[str] = []
    for text in (title, opening_sentence(detail)):
        # Per SENTENCE: a verb governs only its own clause, so "Disposing of R12 and R13" names
        # both while "Closing R44. R2313 is the evidence" names only R44.
        for sentence in re.split(r"[.!?\n]", text or ""):
            for verb in _VERB.finditer(sentence):
                for match in _ID.finditer(sentence):
                    if not (verb.start() - _SLACK <= match.start()
                            and match.end() <= verb.end() + _SLACK):
                        continue
                    claimed = match.group(0).upper()
                    if claimed not in done and claimed not in out:
                        out.append(claimed)
    return out
