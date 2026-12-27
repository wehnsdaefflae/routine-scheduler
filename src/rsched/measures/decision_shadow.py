"""The decision-model shadow stream: its file, and how often its two models agreed on one
routine's finish claims.

A PAIR is a finish claim both the decision model and the prose judge answered; the stream's writer
(`engine/models/screening.py`) says on each row whether they agree. Only the newest `WINDOW` pairs
count: a routine's recipe and models move, so one disagreement holds until a window of newer pairs
has agreed, and not for good. The stream is never trimmed, so a rare routine's pairs are all there.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from rsched.core.paths import jsonl_records

#: The instance-wide stream in `.control/`: agreement is a question over hundreds of calls, and a
#: run directory falls to retention.
SHADOW_FILE = "decision-shadow.jsonl"

#: The fewest pairs that mean anything: agreement over three claims is not evidence.
MIN_PAIRS = 12
#: How many of the newest pairs are read.
WINDOW = 30


@dataclass(frozen=True)
class ClaimAgreement:
    """How many of a routine's newest pairs agreed. `readable` is False when the stream could not
    be read, which is not the same as holding no pair.
    """

    agreed: int
    compared: int
    readable: bool = True

    @property
    def admits(self) -> bool:
        """Whether the decision model may answer in place of the judge: unanimous, over enough."""
        return self.readable and self.compared >= MIN_PAIRS and self.agreed == self.compared


def claim_agreement(routines_home: Path, slug: str) -> ClaimAgreement:
    """The measurement as the stream holds it now."""
    try:
        text = (routines_home / ".control" / SHADOW_FILE).read_bytes().decode(
            "utf-8", errors="replace")
    except FileNotFoundError:
        return ClaimAgreement(agreed=0, compared=0)
    except OSError:
        return ClaimAgreement(agreed=0, compared=0, readable=False)
    # the stream holds every routine's rows, so only the lines naming this one are parsed
    named = "\n".join(line for line in text.split("\n") if slug in line)
    pairs = [row["agree"] for row in jsonl_records(named)
             if row.get("site") == "finish" and row.get("routine") == slug
             and isinstance(row.get("agree"), bool)][-WINDOW:]
    return ClaimAgreement(agreed=sum(pairs), compared=len(pairs))
