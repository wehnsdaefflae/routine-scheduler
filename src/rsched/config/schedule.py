"""The friendly schedule vocabulary and its translation to and from cron — the one door every
writer of a stored cron goes through, and the one reader that describes a cron in words.

A friendly spec is a mapping: `frequency` (manual, disabled, hourly, daily, weekly, monthly,
custom) plus the keys that cadence reads (`SPEC_KEYS`): `time` "HH:MM", `minute` 0-59,
`weekdays` a list of 0-6 with 0=Sunday, `day` 1-31, `cron` a five-field expression. A routine
stores the cron string; a key its cadence does not read is refused, never dropped.
"""

from __future__ import annotations

from typing import Any

from croniter import croniter

WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]

#: The keys each cadence reads beside `frequency` itself. A cadence reads only its own, which
#: is what makes a stray key dangerous: `daily` with `weekdays` would fire every day.
SPEC_KEYS: dict[str, frozenset[str]] = {
    "manual": frozenset(),
    "disabled": frozenset(),
    "custom": frozenset({"cron"}),
    "hourly": frozenset({"minute"}),
    "daily": frozenset({"time"}),
    "weekly": frozenset({"time", "weekdays"}),
    "monthly": frozenset({"time", "day"}),
}


def spec_problem(spec: dict) -> str:
    """Why this spec's keys are not the ones its cadence reads, naming the stray key and the
    keys allowed instead — or "" when they are.

    A misspelled `frequency` key falls through to `manual`, whose legal set is empty, so the
    misspelling itself is the stray key. An unrecognized cadence returns "": that refusal is
    `friendly_to_cron`'s, which names the frequency it cannot translate.
    """
    legal = SPEC_KEYS.get(str(spec.get("frequency", "manual")))
    if legal is None:
        return ""
    if stray := sorted(set(spec) - {"frequency"} - legal):
        freq = spec.get("frequency", "manual")
        takes = ", ".join(sorted(legal)) or "no other key"
        return (f"{', '.join(repr(k) for k in stray)} is not a {freq!r} schedule key "
                f"({freq!r} takes {takes}) — the weekly day list is 'weekdays', a list of "
                f"0-6 with 0=Sunday")
    return ""


def friendly_to_cron(spec: dict | None) -> str:
    """Friendly spec → cron string ('' for manual). Raises ValueError on EVERY bad input —
    shape, value or a key outside the cadence's vocabulary: callers answer a ValueError and
    catch nothing else.
    """
    if spec is None:
        spec = {}
    if not isinstance(spec, dict):
        # ValueError, not TypeError: the contract is one error for any bad spec, shape or value
        raise ValueError(f"a schedule spec is a mapping, got {spec!r}")  # noqa: TRY004
    # before any key is read, so no cadence silently ignores a key it does not look at
    _check(not (stray := spec_problem(spec)), stray)
    freq = spec.get("frequency", "manual")
    if freq in ("manual", "disabled"):
        return ""
    if freq == "custom":
        # five fields: the shape every other cadence produces and cron_to_friendly reads back
        # (croniter alone also takes six)
        cron = spec.get("cron")
        cron = cron.strip() if isinstance(cron, str) else ""
        _check(bool(cron), "a custom schedule needs a cron expression")
        _check(len(cron.split()) == 5 and croniter.is_valid(cron),
               f"not a five-field cron expression: {cron!r}")
        return cron
    if freq == "hourly":
        minute = _int(spec.get("minute", 0), "minute")
        _check(0 <= minute <= 59, "minute must be 0-59")
        return f"{minute} * * * *"
    hh, mm = _parse_time(spec.get("time", "07:00"))
    if freq == "daily":
        return f"{mm} {hh} * * *"
    if freq == "weekly":
        # a SET of weekdays: one day is a one-element set, "not on weekends" is [1,2,3,4,5];
        # cron carries it natively as a day-of-week list
        days_in = spec.get("weekdays")
        if not isinstance(days_in, list) or not days_in:   # explicit — mypy can narrow this
            raise ValueError("weekly needs a non-empty weekdays list (0=Sunday … 6=Saturday)")
        days = sorted({_int(d, "a weekday") for d in days_in})
        _check(all(0 <= d <= 6 for d in days), "weekdays must be 0-6")
        return f"{mm} {hh} * * {','.join(str(d) for d in days)}"
    if freq == "monthly":
        day = _int(spec.get("day", 1), "day")
        _check(1 <= day <= 31, "day must be 1-31")
        return f"{mm} {hh} {day} * *"
    raise ValueError(f"unknown frequency {freq!r}")


def cron_to_friendly(cron: str) -> dict:
    """Cron string → friendly spec. A cron no cadence produces comes back as
    {'frequency': 'custom', 'cron': <raw>}, which friendly_to_cron takes back verbatim.
    """
    cron = (cron or "").strip()
    if not cron:
        return {"frequency": "manual"}
    parts = cron.split()
    if len(parts) != 5:
        return {"frequency": "custom", "cron": cron}
    mn, hr, dom, mon, dow = parts
    try:
        if mon == "*" and dom == "*" and dow == "*" and hr == "*" and mn.isdigit():
            return {"frequency": "hourly", "minute": int(mn)}
        if mon == "*" and mn.isdigit() and hr.isdigit():
            time = f"{int(hr):02d}:{int(mn):02d}"
            if dom == "*" and dow == "*":
                return {"frequency": "daily", "time": time}
            if dom == "*" and (days := _parse_dow(dow)) is not None:
                return {"frequency": "weekly", "time": time, "weekdays": days}
            if dow == "*" and dom.isdigit():
                return {"frequency": "monthly", "time": time, "day": int(dom)}
    except ValueError:
        pass
    return {"frequency": "custom", "cron": cron}


def describe(cron: str) -> str:
    """Human sentence for a cron, using the friendly spec."""
    f = cron_to_friendly(cron)
    freq = f["frequency"]
    if freq == "manual":
        return "Manual"
    if freq == "hourly":
        return f"Every hour at :{f['minute']:02d}"
    if freq == "daily":
        return f"Every day at {f['time']}"
    if freq == "weekly":
        days = f["weekdays"]
        if days == [1, 2, 3, 4, 5]:
            return f"Every weekday at {f['time']}"
        names = [WEEKDAYS[d] for d in days]
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        return f"Every {joined} at {f['time']}"
    if freq == "monthly":
        return f"Every month on day {f['day']} at {f['time']}"
    return f"Custom schedule ({f.get('cron')})"


def _parse_dow(dow: str) -> list[int] | None:
    """A cron day-of-week field as a sorted weekday set, or None when it isn't one. Digits,
    lists and ranges only ('3', '1,3,5', '1-5'): names, steps and mixed forms stay 'custom'.
    """
    days: set[int] = set()
    for part in dow.split(","):
        if part.isdigit():
            days.add(int(part))
        elif "-" in part:
            a, _, b = part.partition("-")
            if not (a.isdigit() and b.isdigit() and int(a) <= int(b)):
                return None
            days.update(range(int(a), int(b) + 1))
        else:
            return None
    if not days or not all(0 <= d <= 6 for d in days):
        return None
    return sorted(days)


def _parse_time(t: str) -> tuple[int, int]:
    try:
        hh, mm = str(t).split(":")
        h, m = int(hh), int(mm)
        _check(0 <= h <= 23 and 0 <= m <= 59, "time must be HH:MM")
        return h, m
    except (ValueError, AttributeError):
        raise ValueError(f"bad time {t!r} (expected HH:MM)") from None


def _int(value: Any, what: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a whole number, got {value!r}") from None


def _check(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)
