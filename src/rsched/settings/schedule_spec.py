"""The `schedule` a PATCH may carry, and the friendly spec's vocabulary as a typed judgement.

Split out of `api_routine_patch.py` (one responsibility per file, like `patch_bindings.py` and
`patch_merge.py`): the schedule vocabulary is read and changed on its own, by whoever is
teaching a caller how to spell a cadence — not while reading the route that applies thirty
other fields.

THE VOCABULARY, for a caller composing a `config_patch` (the PATCH body
`{"schedule": {"friendly": {...}}}`):

| frequency  | the keys it reads, beside `frequency`                              |
|------------|--------------------------------------------------------------------|
| `manual`   | none — the routine fires only when someone clicks Run now          |
| `disabled` | none — switches the routine off (`enabled: false`)                 |
| `hourly`   | `minute` 0-59                                                      |
| `daily`    | `time` "HH:MM", the server's timezone                              |
| `weekly`   | `time`, and `weekdays`: a LIST of 0-6, **0=Sunday** … 6=Saturday   |
| `monthly`  | `time`, and `day` 1-31                                             |
| `custom`   | `cron`: a five-field cron, stored as written                       |

`weekdays` is the key readers get wrong, because it is the only one that is plural and a list:
`weekday: 1` and `hour: 18` are not in the vocabulary at all, and Monday is `[1]`, not `[0]`.
Every refusal below names the stray key and the keys its cadence does take, so the spelling is
learned from the 422 rather than from this table.

The legal keys are NOT restated here: `schedule.SPEC_KEYS` is the one copy, consulted by
`schedule.friendly_to_cron` itself, so a cadence that learns a key cannot acquire a second
vocabulary that drifts from the translator's.
"""

from __future__ import annotations

from croniter import croniter
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from rsched.config import schedule
from rsched.config.timezone import known_tz


class FriendlySpec(BaseModel):
    """A friendly schedule spec, typed — so an unknown key INSIDE `schedule.friendly` is a 422
    naming the stray key, exactly as a stray key beside it already is.

    `extra="forbid"` catches a key in NO cadence's vocabulary; the per-cadence check below
    catches the worse one, a key that is real but belongs to a DIFFERENT cadence. Every
    cadence but `weekly` reads its keys with `spec.get`, so such a key was accepted and
    IGNORED: `{"frequency": "daily", "weekdays": [1]}` asked for Mondays and was answered
    `updated: ["schedule"]` — a success receipt for a routine that then fired every day, with
    nothing saying the day list had been dropped. That is the one failure the typed model
    exists to prevent, and `friendly` was the one field still a free mapping.

    `strict=True`, like the model that holds it: `{"minute": "15"}` is refused rather than
    coerced, because a schedule the caller did not ask for is the failure here whether it
    arrived by a typo or by a silent cast.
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
        """Refuse a key that belongs to another cadence, asking `schedule.SPEC_KEYS` — the
        table `friendly_to_cron` itself reads, so this check cannot allow what the translator
        would drop or refuse what it would honour.

        A misspelled `frequency` is caught here too: it falls through to the `manual` default,
        whose legal set is empty, so the misspelling is itself the stray key and the spec is
        refused rather than read as "this routine never runs".
        """
        if isinstance(data, dict) and (problem := schedule.spec_problem(data)):
            raise ValueError(problem)
        return data


class SchedulePatch(BaseModel):
    """The `schedule` a PATCH may carry, typed for the same reason `BudgetsPatch` is (R102).

    It was a free mapping merged verbatim into routine.yaml's `schedule:`, so a raw `cron`
    croniter rejects — or a zone zoneinfo does not know — was written as given and answered
    `updated: ["schedule"]`, and the next load DROPPED it with a problem (`validate_lenient`):
    a scheduled routine silently became a manual one. A misspelled key landed beside the real
    ones, read by nothing; a non-mapping `friendly` was a 500. All of those are 422s here —
    strict, like `RunGatePatch`, so `"cron": 1` is refused rather than coerced. Switching a
    routine off is not a schedule key: it is the top-level `enabled`, which the friendly
    "disabled" cadence writes.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    friendly: dict | None = None    # {"frequency": …} — translated to cron + the server's tz
    cron: str | None = None
    tz: str | None = None

    # an explicit null reaches an after-validator too; it means "not sent" (exclude_none)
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

        The judgement is the typed model's; the stored shape stays the dict the appliers hand
        to `friendly_to_cron`, and that is deliberate rather than a half-measure. The three
        doors into `apply_updates` dump their patch with `exclude_none`, under which a null
        reads as "not sent" — so a nested model would dump `{"minute": None}` as a spec with no
        minute at all, and `{"frequency": "hourly", "minute": None}` would stop being the
        refusal it is today and start writing a schedule the caller never asked for: minute 0,
        answered as a success. A field whose whole purpose is to stop that must not introduce
        it. What reaches the translator is therefore unchanged, and every VALUE refusal
        (`time: "25:00"`, `weekdays: [9]`, an unknown cadence) keeps its one voice there,
        answered 400; the key vocabulary and the field types are refused here, answered 422.
        """
        if v is not None:
            FriendlySpec.model_validate(v)
        return v
