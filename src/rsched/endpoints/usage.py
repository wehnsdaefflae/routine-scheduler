"""The usage reading — what every adapter reports for one call, and how readings add up.

Keys: `in` (fresh input) and `out` always; `cached_in` (prompt-cache reads) and `cache_write`
when there was any; `cost`, the dollars the provider REPORTED it billed; `notional`, dollars at
list price (`catalog.prices`). Cache traffic stays OUT of `in`, so a token budget keeps its
meaning. Zero and absent are the same thing, except for `notional`: 0.0 is a free route, absent
is one nobody prices.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

#: The token classes of a reading, in the order a rates list prices them.
TOKEN_KEYS = ("in", "out", "cached_in", "cache_write")
_DOLLAR_KEYS = ("cost", "notional")
#: The keys a provider's raw usage block reports its bill under, in order of preference:
#: OpenRouter's `cost` (a number) and an Otari gateway's `cost_usd` (a six-decimal string,
#: `"0.000000"` for a subscription model — which IS that call's bill).
_REPORTED_COST_KEYS = ("cost", "cost_usd")


def reading(raw: dict, *, fresh_in: int, out: int, cached_in: int = 0,
            cache_write: int = 0) -> dict:
    """ONE call's usage, from the counts its wire reported — the one place a reading is built.

    Reading the wire's key names and its cache arithmetic stays the adapter's; the shape is
    owned here, with `cost` set exactly when `raw` reports a bill. `fresh_in` is clamped at
    zero: a wire whose breakdown exceeds its own total must not yield a negative count.
    """
    usage: dict = {"in": max(int(fresh_in), 0), "out": int(out)}
    if cached_in:
        usage["cached_in"] = int(cached_in)
    if cache_write:
        usage["cache_write"] = int(cache_write)
    if (cost := reported_cost(raw)) is not None:
        usage["cost"] = cost
    return usage


def reported_cost(raw: dict) -> float | None:
    """The dollars a provider reported it billed for one call, from its raw usage block: the
    first `_REPORTED_COST_KEYS` entry holding a finite, non-negative number or a string
    spelling one. A missing or malformed figure is None — never zero, never a guess.
    """
    for key in _REPORTED_COST_KEYS:
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, int | float | str):
            continue
        try:
            amount = Decimal(str(value).strip())
        except InvalidOperation:
            continue
        if amount.is_finite() and amount >= 0:
            return float(amount)
    return None


def fold_usage(total: dict, delta: dict) -> None:
    """Add one reading into a running total, IN PLACE.

    Dollars round to six places on every add: totals are re-added across a resumed run's legs,
    where float error compounds. A total that must REPORT `in`/`out` seeds them before folding.
    """
    for key in TOKEN_KEYS:
        if delta.get(key):
            total[key] = total.get(key, 0) + int(delta[key])
    for key in _DOLLAR_KEYS:
        # a free call folds as a price of 0.0; a billed 0 stays absent, like every other zero
        if delta.get(key) or (key == "notional" and delta.get(key) is not None):
            total[key] = round(total.get(key, 0.0) + float(delta[key]), 6)


def summed(*readings: dict) -> dict:
    """Several requests' usage as ONE reading — a re-asked turn cost both requests."""
    total: dict = {"in": 0, "out": 0}
    for one in readings:
        fold_usage(total, one)
    return total


def dollars_spent(usage: dict | None) -> float:
    """What a reading (or a fold of them) cost in dollars — the figure a cost budget meters;
    0.0 when it was neither billed nor priced.

    `notional` first: it is stamped on every completion and equals a reported `cost` wherever
    one exists. `cost` covers a reading that never passed the pricing seam.
    """
    usage = usage or {}
    for key in ("notional", "cost"):
        if usage.get(key):
            return float(usage[key])
    return 0.0


def cache_read_share(usage: dict | None) -> float | None:
    """Prompt-cache reads ÷ all cache traffic — the one number that tells a working cache from
    a broken one, since a transport that re-writes its whole conversation every turn still
    reads its static prefix.

    None when there is no cache traffic at all: absence is not a low share.
    """
    reads = int((usage or {}).get("cached_in") or 0)
    writes = int((usage or {}).get("cache_write") or 0)
    total = reads + writes
    return reads / total if total else None
