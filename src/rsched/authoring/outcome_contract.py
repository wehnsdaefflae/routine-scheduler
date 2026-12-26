"""The OUTCOME CONTRACT a routine is created with, read from the lines its creation settled.

`create_routine` carries `produces`: what the person said the routine exists to produce, in
their words. One line names who the results are for, and one line per measure the number:

    principal: Alex
    interviews · count · higher — interviews or calls booked with a client

Every route that creates a routine requires it, and the person's confirmation of the draft is
the accept: scaffold writes it into routine.yaml and derives `scripts/outcome.py` from it.
"""

from __future__ import annotations

import re

from pydantic import ValidationError

from rsched.config.outcome import OutcomeConfig

FORM = ("`principal: <who the results are for>` once, then one line per measure: "
        "`<id> · <count|level> · <higher|lower> — <what it counts, in their words>`")

_PRINCIPAL = re.compile(r"^\s*principal\s*:\s*(.+?)\s*$", re.IGNORECASE)
_MEASURE = re.compile(r"^\s*([A-Za-z0-9_-]+)\s*[·|]\s*(count|level)\s*[·|]\s*(higher|lower)"
                      r"\s*(?:—|–|-{1,2})\s*(.+?)\s*$", re.IGNORECASE)


def parse(lines: list[str]) -> OutcomeConfig | str:
    """The contract the lines declare, or ONE sentence naming what is wrong with them."""
    if not lines:
        return f"no outcome was given — {FORM}"
    principal, measures = "", []
    for line in lines:
        if m := _PRINCIPAL.match(line):
            if principal:
                return "two `principal:` lines — the results are for one principal"
            principal = m[1]
        elif m := _MEASURE.match(line):
            measures.append({"id": m[1].lower(), "kind": m[2].lower(),
                             "better": m[3].lower(), "label": m[4]})
        else:
            return f"{line!r} is in neither form — {FORM}"
    try:
        return OutcomeConfig.model_validate({"principal": principal, "measures": measures})
    except ValidationError as exc:
        return "; ".join(f"{'.'.join(map(str, e['loc'])) or 'outcome'}: {e['msg']}"
                         for e in exc.errors())


def refusal(slug: str, why: str) -> dict:
    """`create_routine`'s observation for a contract that is absent or malformed."""
    return {"kind": "create_routine", "slug": slug, "rejected": True,
            "reason": f"the outcome contract is not settled ({why}). Nothing was created. Ask "
                      "the user what this routine exists to PRODUCE and for whom, counted how "
                      "— an ask_user with options — and carry their answer in `produces`."}


def done_when_line(cfg: OutcomeConfig) -> str:
    """The recipe's Done-when line for the contract. It names every measure as a word, which
    the setup surface checks (`setup/routine.names_a_measure`), and it names `**Work:**`
    because the action schema puts the outcome in that part of a finish summary.
    """
    ids = ", ".join(m.id for m in cfg.measures)
    return ("the run's summary opens its `**Work:**` part with the outcome as "
            f"scripts/outcome.py counts it: {ids}")
