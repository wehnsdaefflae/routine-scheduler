"""The request models of the two routine-shaped PATCH surfaces — `RoutinePatch` and
`ConversationPatch` — and the typed fields they carry (`SchedulePatch`, `BudgetsPatch`).

Every model forbids unknown keys: a misspelled field silently dropped would read as "saved" to a
caller that verifies its patch against the `updated` list, so a stray key is a 422 naming it.
A null means "not sent" (the routes dump with `exclude_none`), and field ORDER is the order of
the `updated` list a route answers with. The models live below the web layer because the filing
checks judge a proposal with the same model its apply will use.
"""

from __future__ import annotations

from typing import Annotated

from croniter import croniter
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    StrictBool,
    field_validator,
    model_validator,
)

from rsched.config import schedule
from rsched.config.base import DEFAULT_BUDGETS, Isolation, RootCheck
from rsched.config.outcome import OutcomeConfig
from rsched.config.rungate import RunGatePatch
from rsched.config.timezone import known_tz


def _check_budgets(value: dict[str, int]) -> dict[str, int]:
    """Every named budget is one the loader keeps (`DEFAULT_BUDGETS`). Any integer passes:
    -1 means unlimited wherever a budget honours it.
    """
    if unknown := [k for k in value if k not in DEFAULT_BUDGETS]:
        raise ValueError(f"unknown budget {', '.join(sorted(unknown))} "
                         f"(expected one of {', '.join(DEFAULT_BUDGETS)})")
    return dict(value)


#: The budgets a PATCH may set. Typed because the loader DROPS an unknown budget key and a
#: non-integer value, which then reverts to its default: an untyped mapping would answer
#: `updated: ["budgets"]` for a change the next load undid.
BudgetsPatch = Annotated[dict[str, int], AfterValidator(_check_budgets)]


class FriendlySpec(BaseModel):
    """A friendly schedule spec (`schedule.friendly`), typed so a key no cadence reads, or one
    that belongs to a DIFFERENT cadence, is refused instead of accepted and ignored —
    `{"frequency": "daily", "weekdays": [1]}` would otherwise save and fire every day.

    Strict: `{"minute": "15"}` is refused rather than coerced. The legal keys per cadence are
    `schedule.SPEC_KEYS`, the table the translator itself reads.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    frequency: str | None = None
    time: str | None = None                 # daily/weekly/monthly, "HH:MM" in the server's tz
    minute: int | None = None               # hourly
    weekdays: list[int] | None = None       # weekly — 0-6, 0=Sunday (plural, and a LIST)
    day: int | None = None                  # monthly
    cron: str | None = None                 # custom — five fields, stored as written

    @model_validator(mode="before")
    @classmethod
    def _keys_are_this_cadence_s(cls, data: object) -> object:
        """Refuse a key of another cadence. A misspelled `frequency` reads as `manual`, whose
        legal set is empty, so the misspelling is itself the stray key.
        """
        if isinstance(data, dict) and (problem := schedule.spec_problem(data)):
            raise ValueError(problem)
        return data


class SchedulePatch(BaseModel):
    """The `schedule` a PATCH may carry: a friendly spec, or a raw cron with its zone.

    Typed so a cron croniter rejects, an unknown zone or a misspelled key is a 422 here rather
    than a value the next load drops — which would turn a scheduled routine into a manual one
    under a success receipt. Switching a routine off is the top-level `enabled`, never a
    schedule key.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    friendly: dict | None = None    # {"frequency": …} — translated to cron + the server's tz
    cron: str | None = None
    tz: str | None = None

    @field_validator("tz")
    @classmethod
    def _tz_known(cls, v: str | None) -> str | None:
        return v if v is None else known_tz(v)

    @field_validator("cron")
    @classmethod
    def _cron_parses(cls, v: str | None) -> str | None:
        if v and v.strip() and not croniter.is_valid(v):
            raise ValueError(f"not a cron expression: {v!r}")
        return v

    @field_validator("friendly")
    @classmethod
    def _friendly_vocabulary(cls, v: dict | None) -> dict | None:
        """Judge the spec through `FriendlySpec` and pass on the MAPPING that was sent.

        The field stays a dict on purpose: a nested model would dump `{"minute": None}` as a
        spec with no minute under `exclude_none`, and `{"frequency": "hourly", "minute": None}`
        would stop being a refusal and write minute 0. Keys and types are refused here (422);
        every VALUE refusal stays with the translator (400).
        """
        if v is not None:
            FriendlySpec.model_validate(v)
        return v


class RoutinePatch(BaseModel):
    """The body of `PATCH /routines/{slug}`, and the shape of a routine `config_patch`."""

    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool | None = None       # the off switch — strict, so `"no"` is a 422
    run_gate: RunGatePatch | None = None    # partial — validated MERGED over the stored gate
    schedule: SchedulePatch | None = None
    budgets: BudgetsPatch | None = None
    models: dict | None = None              # {main|tool_call|uncensored: catalog name,
    #                                          decision|decision_media: decision model}
    efforts: dict | None = None             # {main|tool_call|uncensored: effort level}
    # REPLACED whole, and the one field whose explicit null is kept: it CLEARS the contract.
    outcome: OutcomeConfig | None = None
    connections: dict | None = None         # {provider: account-label}
    grants: dict | None = None              # {entity-id: bool} decision rows
    machines: list[str] | None = None       # catalog machine names
    root_check: RootCheck | None = None
    isolation: Isolation | None = None      # where its commands run
    name: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    permissions: list[str] | None = None    # held conduct-doc slugs — REPLACE wholesale
    capabilities: dict | None = None        # raised to the held docs' requires, floored back
    rules: list[str] | None = None          # general-rule slugs — REPLACE wholesale
    improve: bool | None = None             # the routine-improver's passes
    chain_actions: bool | None = None       # whether a reply's actions chain
    pattern: str | None = None              # the settings pattern followed; `""` follows none
    shared_reminders: list[str] | None = None   # shared reminder ids — REPLACE wholesale
    deliberation: str | None = None         # TUNING: a `DELIBERATION_LEVELS` stop
    ladder: dict | None = None              # {enabled, rung_height} — merged partial
    ladder_turn_interval: int | None = None    # TUNING: turns between escalations
    # TUNING: a rung's own turn cap. 0 is the one spelling of "derive it" — a null reads as
    # "not sent", so it could not clear a pinned value.
    oversight_turns: int | None = None
    keep_runs: int | None = None            # retention.keep_runs
    fs_read_roots: list[str] | None = None
    triggers_remove: list[str] | None = None   # trigger ids to DROP — a patch never mints one
    fs_write_roots: list[str] | None = None


class ConversationPatch(BaseModel):
    """The body of `PATCH /conversations/{slug}`, and the shape of a conversation's
    `config_patch` about itself.
    """

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    tags: list[str] | None = None
    workdir: str | None = None              # by convention the first write root
    budgets: BudgetsPatch | None = None
    models: dict | None = None
    efforts: dict | None = None             # REPLACE wholesale
    machines: list[str] | None = None       # REPLACE wholesale
    root_check: RootCheck | None = None
    isolation: Isolation | None = None      # where its commands run
    connections: dict | None = None         # {provider: account}
    deliberation: str | None = None         # TUNING — applies at the next reply
    fs_read_roots: list[str] | None = None  # REPLACE wholesale
    fs_write_roots: list[str] | None = None
    ladder: dict | None = None              # {enabled, rung_height} — merged partial
    ladder_turn_interval: int | None = None    # TUNING
    oversight_turns: int | None = None      # TUNING
