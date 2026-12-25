"""What each routine spent per calendar month, off the durable usage stream — the series that
outlives the run dirs retention removes, and answers whether a routine is growing.
"""

from __future__ import annotations

import re
from collections import defaultdict

from rsched.config import ServerConfig
from rsched.fleet.incarnations import resolver
from rsched.runs.usage_stream import usage_runs

#: A detached background task's slug (`core.ids.background_task_id`), read back to its owner.
_BACKGROUND_SLUG = re.compile(r"bg-(.+)-[0-9a-f]{8}")


def monthly_spend(server: ServerConfig) -> dict:
    """`{"months": [ascending], "by_routine": {slug: {month: {runs, tokens, volume, notional,
    unpriced_runs, cost, referrals}}}}`, routines by the latest month's `volume`, descending —
    the whole context processed, which neither `tokens` (no cache) nor `cost` (0.0 on a
    subscription) can rank.

    `notional` sums what was priced; `unpriced_runs` counts the runs that used tokens at no
    recorded price, so 0.0 beside 0 unpriced is a free route.

    One count per top-level RUN, in the month its newest leg ended; a child's spend is already
    in its parent's. A background task counts for the conversation that launched it, and an
    archived routine keeps its runs apart from a new one that took its slug.
    """
    months: set[str] = set()
    by_routine: dict[str, dict[str, dict]] = defaultdict(dict)
    name_of = resolver(server.routines_home)
    for rec in usage_runs(server.routines_home):
        if rec.get("depth"):
            continue
        month = str(rec.get("ts") or "")[:7]
        if len(month) != 7:
            continue
        try:        # all of it before any of it is added: a malformed record is skipped whole
            tokens = int(rec.get("tokens") or 0)
            volume = int(rec.get("volume") or 0)
            notional = float(rec.get("notional_cost") or 0.0)
            cost = float(rec.get("cost") or 0.0)
            referrals = int(rec.get("referrals") or 0)
        except (TypeError, ValueError):
            continue
        task = _BACKGROUND_SLUG.fullmatch(str(rec.get("routine") or ""))
        slug = task.group(1) if task else (name_of(rec) or "?")
        months.add(month)
        cell = by_routine[slug].setdefault(month, {"runs": 0, "tokens": 0, "volume": 0,
                                                   "notional": 0.0, "unpriced_runs": 0,
                                                   "cost": 0.0, "referrals": 0})
        cell["runs"] += 1
        cell["tokens"] += tokens
        cell["volume"] += volume
        cell["notional"] = round(cell["notional"] + notional, 6)
        cell["unpriced_runs"] += int(bool(tokens or volume)
                                     and rec.get("notional_cost") is None)
        cell["cost"] = round(cell["cost"] + cost, 6)
        cell["referrals"] += referrals
    latest = max(months, default="")
    ordered = sorted(by_routine.items(),
                     key=lambda kv: kv[1].get(latest, {}).get("volume", 0), reverse=True)
    return {"months": sorted(months), "by_routine": dict(ordered)}
