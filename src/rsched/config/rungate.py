"""routine.yaml's `run_gate:` block — whether a scheduled fire first asks its checks if there
is work (docs/run-gates.md) — as the whole form a routine declares and the partial a PATCH
sends.

Strict where the rest of routine.yaml is lenient: an unknown key or an invalid check is
refused, because a gate that loaded on defaults would silently admit or skip every fire.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class RunGateConfig(BaseModel):
    """The gate a routine declares. `checks` is the gate's check vocabulary
    (`rsched/scheduling/gates/checks.py`); its `script` kind is the routine's own
    `scripts/admit.py`.
    """

    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    timeout_s: int = Field(default=30, ge=1, le=300)
    checks: list[dict] = Field(default_factory=list)
    run_written: bool = True   # a run's state/next-gate.json may replace `checks`

    @field_validator("checks")
    @classmethod
    def _known_checks(cls, v: list[dict]) -> list[dict]:
        # deferred: scheduling sits above config, and the check vocabulary is its own
        from rsched.scheduling.gates.checks import validate

        if problems := validate(v):
            raise ValueError("; ".join(problems))
        return v

    @model_validator(mode="after")
    def _enabled_needs_a_check(self) -> RunGateConfig:
        # an enabled gate with nothing to ask would have to invent an answer: "skip" loses
        # every fire, "run" is no gate at all
        if self.enabled and not self.checks:
            raise ValueError("an enabled gate needs at least one check")
        return self


class RunGatePatch(BaseModel):
    """A PARTIAL run gate: each field optional, the merge over the stored gate validated
    whole by `RunGateConfig`.
    """

    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool | None = None
    timeout_s: int | None = Field(default=None, ge=1, le=300)
    checks: list[dict] | None = None
    run_written: bool | None = None
