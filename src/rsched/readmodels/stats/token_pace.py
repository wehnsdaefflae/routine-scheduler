"""How many tokens this month has taken so far, and where that rate lands by month end: per
routine and for the whole instance, over `spend.monthly_spend`'s series.

A rate and a destination, never a share of a ceiling: per-routine token budgets are normally
unset, and a subscription's window belongs to the gateway that owns the login. `elapsed_frac`
rides every projection, saying how much of the month it was extrapolated from. Both `tokens` (no
prompt cache) and `volume` (the whole context) are carried: which one a provider counts depends
on the route.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import UTC, datetime

#: Below this share of the month no projection is offered: one heavy run on the 1st would
#: project thirty times itself.
MIN_ELAPSED_FRAC = 0.15

#: `volume` above this multiple of last month's reads as growing; the console's spend line
#: applies the same factor to the same series.
GROWING_FACTOR = 1.2


def pace(monthly: dict, slug: str, *, now: datetime | None = None) -> dict | None:
    """One routine's month so far, or None when the series holds no run of it this month. A
    `projected_*` is None, not 0, while the month is too young to extrapolate from.
    """
    months = monthly.get("months") or []
    cells = (monthly.get("by_routine") or {}).get(slug) or {}
    current = cells.get(months[-1]) if months else None
    if not current:
        return None
    prev_month = months[-2] if len(months) > 1 else None
    prev = cells.get(prev_month) if prev_month else None
    volume = int(current.get("volume") or 0)
    return {
        **_reading(months[-1], int(current.get("tokens") or 0), volume, now),
        "notional": float(current.get("notional") or 0.0),
        "runs": int(current.get("runs") or 0),
        "prev_month": prev_month if prev else None,
        "prev_tokens": int(prev.get("tokens") or 0) if prev else None,
        "growing": bool(prev and volume > (prev.get("volume") or 0) * GROWING_FACTOR),
    }


def fleet_pace(monthly: dict, *, now: datetime | None = None) -> dict | None:
    """The same reading summed over every routine, since a subscription window is spent by all
    of them at once; None when the series is empty.
    """
    months = monthly.get("months") or []
    if not months:
        return None
    month, now = months[-1], now or datetime.now(UTC)
    cells = [row.get(month) or {} for row in (monthly.get("by_routine") or {}).values()]
    notional = sum(float(cell.get("notional") or 0.0) for cell in cells)
    reading = _reading(month, sum(int(cell.get("tokens") or 0) for cell in cells),
                       sum(int(cell.get("volume") or 0) for cell in cells), now)
    projected = _projected(notional, _month_progress(month, now))
    return {**reading, "notional": round(notional, 4),
            "projected_notional": round(projected, 2) if projected is not None else None}


def _reading(month: str, tokens: int, volume: int, now: datetime | None) -> dict:
    """The part both readings share: the month's totals and their projections."""
    frac = _month_progress(month, now)
    ahead = {f"projected_{name}": _projected(total, frac)
             for name, total in (("tokens", tokens), ("volume", volume))}
    return {"month": month, "tokens": tokens, "volume": volume, "elapsed_frac": round(frac, 4),
            **{name: round(total) if total is not None else None
               for name, total in ahead.items()}}


def _projected(total: float, frac: float) -> float | None:
    """`total` carried at its own rate to the month's end; None before `MIN_ELAPSED_FRAC`."""
    return total / frac if frac >= MIN_ELAPSED_FRAC else None


def _month_progress(month: str, now: datetime | None) -> float:
    """The share of `month` (YYYY-MM) elapsed at `now`: 1.0 for a month already over, or a key
    that names none, and 0.0 for one not begun (clock skew).
    """
    now = now or datetime.now(UTC)
    try:
        year, mon = (int(part) for part in month.split("-", 1))
    except ValueError:
        return 1.0
    if (year, mon) != (now.year, now.month):
        return 1.0 if (year, mon) < (now.year, now.month) else 0.0
    elapsed = (now.day - 1) + (now.hour * 3600 + now.minute * 60 + now.second) / 86_400
    return elapsed / monthrange(year, mon)[1]
