"""What the instance SPENT: the Stats tab's usage roll-up, and the fleet's token pace this month.

Read-only and recomputed per call, with every input cached only behind a stat fingerprint of the
file it comes from, so a run that just finished shows up on the next call.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from rsched.readmodels.costs.cache_gap import cache_gap
from rsched.readmodels.costs.compression import compression_stats
from rsched.readmodels.stats.recipe_size import recipe_sizes
from rsched.readmodels.stats.spend import monthly_spend
from rsched.readmodels.stats.token_pace import fleet_pace
from rsched.readmodels.stats.usage import aggregate
from rsched.readmodels.stats.util_calls import util_stats

router = APIRouter(tags=["stats"])


@router.get("/stats")
def stats(request: Request) -> dict:
    """The full usage roll-up over both homes: `aggregate`'s totals and by_* slices, and beside
    them `monthly` (per-routine spend, which survives run retention), `utils` (per-util
    execution stats), `recipes` (each recipe's length against its git baseline), `compression`
    (what the output compressor saved and had refused) and `cache_gap` (what each fire's cold
    first turn was billed above a cache read).
    """
    server = request.app.state.server
    return {**aggregate(server), "monthly": monthly_spend(server),
            "utils": util_stats(server), "recipes": recipe_sizes(server),
            "compression": compression_stats(server), "cache_gap": cache_gap(server)}


@router.get("/routines-token-pace")
def routines_token_pace(request: Request) -> dict:
    """`{"fleet": {...}}` — tokens, volume and notional $ this month, with a month-end
    projection once the month is far enough along to extrapolate from (None before that).

    The fleet's sum is its own reading because every routine spends one subscription window;
    a routine's own pace rides its card (`api_routine_cards`).
    """
    return {"fleet": fleet_pace(monthly_spend(request.app.state.server))}
