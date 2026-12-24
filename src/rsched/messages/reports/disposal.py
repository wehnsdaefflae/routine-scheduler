"""What a report DISPOSES OF: the exchange it answers, the rows it settles, and whether it is
itself terminal. A pure value — ids are normalized once, here, and a `closes` with nothing to
complete is dropped with the drop recorded, so no reader downstream re-derives either.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Disposal:
    """One decision with three faces, kept in one value so they cannot drift apart.

    - `answers` — the ONE report id this reply belongs to, the exchange record.
    - `settles` — every id this reply terminally disposes of.
    - `closes` — this reply is itself born settled. Valid beside either disposal; with neither
      it has nothing to complete and is dropped.
    - `closes_dropped` — that a `closes` was dropped. Derived, never a caller's to assert: it is
      what lets every surface SAY the correction happened instead of swallowing it.
    """

    answers: str = ""
    closes: bool = False
    settles: tuple[str, ...] = ()
    closes_dropped: bool = False

    def __post_init__(self) -> None:
        # The ledger stores ids upper-cased, and a case-sensitive reader must match them.
        object.__setattr__(self, "answers", str(self.answers or "").strip().upper())
        object.__setattr__(self, "settles",
                           tuple(str(i).strip().upper() for i in self.settles if str(i).strip()))
        dropped = bool(self.closes) and not (self.answers or self.settles)
        if dropped:
            object.__setattr__(self, "closes", False)
        object.__setattr__(self, "closes_dropped", dropped)
