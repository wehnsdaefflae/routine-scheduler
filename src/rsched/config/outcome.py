"""A routine's OUTCOME CONTRACT — routine.yaml's `outcome:` block: who the routine produces
results for, and the numbers that say they came.

It is the operator's declaration, so no run redefines what counts as its own success: the
routine's `scripts/outcome.py` computes the values at every run's end and the engine records
them (engine/finish/outcome.py). Distinct from the FINISH LINE, which says when a routine is
done for good. Strict, so the loader, the PATCH edge and the setup surface read one answer.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from rsched.core.ids import is_slug

#: More measures than a person reads at a glance is a dashboard, not an outcome.
MAX_MEASURES = 6


class OutcomeMeasure(BaseModel):
    """One number the routine exists to move."""

    model_config = ConfigDict(extra="forbid", strict=True)

    # The key `scripts/outcome.py` prints the value under, and what a Done-when line names.
    id: str = Field(min_length=1, max_length=40)
    # What a person reads beside the number ("interviews or calls booked with a client").
    label: str = Field(min_length=1, max_length=120)
    # `count`: a running total that only grows — a period's value is the difference of two
    # readings. `level`: a current reading — the reading itself is the value.
    kind: Literal["count", "level"] = "count"
    # Which way is progress. A weight is `lower`; nearly everything else is `higher`.
    better: Literal["higher", "lower"] = "higher"

    @field_validator("id")
    @classmethod
    def _key(cls, v: str) -> str:
        if not is_slug(v.replace("_", "-")):
            raise ValueError(f"{v!r} is not a key (lower case, digits, - or _)")
        return v


class OutcomeConfig(BaseModel):
    """`{principal, measures}` — who the results are for, and the numbers that say they came."""

    model_config = ConfigDict(extra="forbid", strict=True)

    principal: str = Field(min_length=1, max_length=80)
    measures: list[OutcomeMeasure] = Field(min_length=1, max_length=MAX_MEASURES)

    @field_validator("measures")
    @classmethod
    def _unique(cls, v: list[OutcomeMeasure]) -> list[OutcomeMeasure]:
        ids = [m.id for m in v]
        if dupes := sorted({i for i in ids if ids.count(i) > 1}):
            raise ValueError(f"measure ids repeat: {', '.join(dupes)}")
        return v
