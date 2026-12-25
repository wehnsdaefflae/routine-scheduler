"""What the lossless output compressor bought each routine, and what it cost to find out.

Folded from the durable usage stream, so it survives run retention. A record written without a
`compression` tally is outside the window, never a zero; `since` names the first record inside
it, so the table never implies a longer history than it has. Records of every depth are summed:
a child run's tally is its own, and no parent folds it in.
"""

from __future__ import annotations

from rsched.config import ServerConfig
from rsched.fleet.incarnations import resolver
from rsched.runs.usage_stream import reading, usage_runs

#: The outcomes a command output's compression can have (the `status` of
#: `engine.observations.capture`'s metrics).
STATUSES = ("applied", "unchanged", "fallback", "skipped")
#: The outcomes where the compressor actually RAN — the ones that cost the run its time.
ATTEMPTED = ("applied", "unchanged", "fallback")


def _count(value: object) -> int:
    """A tally's number for summing: a malformed one adds nothing."""
    return int(reading(value) or 0)


def _cell(name: str) -> dict:
    return {"routine": name, "runs": 0, "tokens_saved": 0, "seconds": 0.0,
            "first": "", "last": "", **dict.fromkeys(STATUSES, 0)}


def _with_derived(cell: dict) -> dict:
    """`cell` plus `candidates` (command outputs considered) and `attempts` (compressor runs)."""
    return {**cell, "candidates": sum(cell[s] for s in STATUSES),
            "attempts": sum(cell[s] for s in ATTEMPTED)}


def compression_stats(server: ServerConfig) -> dict:
    """`{"rows": [...], "totals": {...}, "since": iso|None, "records": n}` — one row per
    routine that has reported a tally, most estimated tokens saved first; a routine archived
    and created again is two rows, the old one under its archive's name.

    `applied ÷ attempts` is the hit rate; a `fallback` is a result the engine's own
    verification refused: the run paid for it and got nothing.
    """
    rows: dict[str, dict] = {}
    since = ""
    records = 0
    name_of = resolver(server.routines_home)
    for rec in usage_runs(server.routines_home):
        tally = rec.get("compression")
        if not isinstance(tally, dict):
            continue
        records += 1
        name = name_of(rec) or "?"
        cell = rows.setdefault(name, _cell(name))
        cell["runs"] += 1
        for status in STATUSES:
            cell[status] += _count(tally.get(status))
        cell["tokens_saved"] += _count(tally.get("tokens_saved"))
        cell["seconds"] = round(cell["seconds"] + (reading(tally.get("ms")) or 0.0) / 1000, 1)
        if ts := str(rec.get("ts") or ""):
            since = min(since or ts, ts)
            cell["last"] = max(cell["last"], ts)
            cell["first"] = min(cell["first"] or ts, ts)

    totals = _cell("(all)")
    for cell in rows.values():
        for key in ("runs", "tokens_saved", *STATUSES):
            totals[key] += cell[key]
        totals["seconds"] = round(totals["seconds"] + cell["seconds"], 1)
    ordered = sorted(rows.values(), key=lambda c: (-c["tokens_saved"], c["routine"]))
    return {"rows": [_with_derived(c) for c in ordered], "totals": _with_derived(totals),
            "since": since or None, "records": records}
