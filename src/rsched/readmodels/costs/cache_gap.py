"""What a COLD START costs on every fire, per routine: the prompt cache the provider dropped in
the gap BETWEEN two fires, which the next fire's first turn re-writes at the cache-write rate.

Read off each retained run's TRANSCRIPT: the usage stream sums a leg's cache traffic, and a cold
first write cannot be told from the run's own later re-reads there. A fire whose first turn
cannot be read is UNDETERMINED and stays in the denominator: a partial measurement must never
read as a complete one. `premium_usd` is an UPPER BOUND on what a warm cache would save.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import memo
from rsched.endpoints.catalog.prices import price_for
from rsched.runs.transcript import open_bytes

#: How many lines of a transcript's head may be read looking for the first metered turn. Far
#: above where that row really sits: injections, errors and answers push it down, and a tight
#: window would drop the routines with the most inbox traffic, which are the expensive ones.
HEAD_LINES = 200

#: The token counts a usage row carries (`endpoints.usage.TOKEN_KEYS`). A row holding any of
#: them is a metered turn — whether or not it also names its model.
_TOKEN_KEYS = ("in", "out", "cached_in", "cache_write")

#: Per HOME, each transcript's first usage, vouched for by that file's own stat. A table of this
#: module's own because the shared memo is bounded below the number of runs a home retains: one
#: pass would evict its own entries, and every other view's.
_FIRST_USAGE: dict[str, dict[str, tuple[tuple, dict | None]]] = {}


@dataclass
class _Gap:
    """The fires of one routine (or of all of them) by the state their first turn found the
    cache in; `cold + warm + nocache + undetermined` is always `fires`.
    """

    fires: int = 0
    cold: int = 0
    warm: int = 0
    nocache: int = 0
    undetermined: int = 0
    cold_tokens: int = 0
    warm_read_tokens: int = 0
    #: What warm fires still wrote. Lost prefix and new content cannot be told apart in a usage
    #: row, so the quantity is carried and never priced.
    warm_write_tokens: int = 0
    premium_usd: float = 0.0
    unpriced: int = 0
    last_cold: str = ""

    def count(self, usage: dict | None, ts: str, prices_home: Path) -> None:
        """Count the fire started at `ts` by its first metered turn, None when unreadable."""
        self.fires += 1
        if usage is None:
            self.undetermined += 1
            return
        written = int(usage.get("cache_write") or 0)
        read = int(usage.get("cached_in") or 0)
        if read:
            self.warm += 1
            self.warm_read_tokens += read
            self.warm_write_tokens += written
        elif written:
            self.cold += 1
            self.cold_tokens += written
            self.last_cold = max(self.last_cold, ts)
            premium = _premium(prices_home, str(usage.get("model") or ""), written)
            if premium is None:
                self.unpriced += 1
            else:
                self.premium_usd = round(self.premium_usd + premium, 6)
        else:
            self.nocache += 1      # no cache traffic reported at all: absence is not a hit

    def add(self, other: _Gap) -> None:
        """Fold another routine's fires into this total."""
        self.fires += other.fires
        self.cold += other.cold
        self.warm += other.warm
        self.nocache += other.nocache
        self.undetermined += other.undetermined
        self.cold_tokens += other.cold_tokens
        self.warm_read_tokens += other.warm_read_tokens
        self.warm_write_tokens += other.warm_write_tokens
        self.premium_usd = round(self.premium_usd + other.premium_usd, 6)
        self.unpriced += other.unpriced
        self.last_cold = max(self.last_cold, other.last_cold)

    def row(self) -> dict:
        """The served row: every count; the premium per cold fire over the `priced_cold` ones it
        was read from, since a fire with no price adds nothing to it; and the share of a warm
        first turn's cache traffic that was read (None with no warm fire to read it from).
        """
        priced = self.cold - self.unpriced
        warm_total = self.warm_read_tokens + self.warm_write_tokens
        return {**asdict(self),
                "priced_cold": priced,
                "per_cold_fire": round(self.premium_usd / priced, 6) if priced else 0.0,
                "warm_read_share": (round(self.warm_read_tokens / warm_total, 4)
                                    if warm_total else None)}


def _premium(prices_home: Path, model: str, written: int) -> float | None:
    """What writing `written` prefix tokens cost above reading them from the cache, or None when
    the recorded price table does not price `<endpoint>/<model>` — never an estimate.
    """
    endpoint, sep, name = model.partition("/")
    rates = price_for(prices_home, endpoint, name) if sep else None
    if rates is None:
        return None
    _fresh, _out, cache_read, cache_write = rates
    if cache_read is None or cache_write is None:
        return None
    return written * (cache_write - cache_read) / 1_000_000


def _read_first_usage(path: Path) -> dict | None:
    """The first METERED `usage` in a transcript's head, or None when none can be read.

    Metered means it carries a token count, not that it names a model: the cache state of a row
    without one is plainly readable even though its price is not. Never raises — a run dir being
    written or a vanished transcript is one undetermined fire, not a failed view.
    """
    try:
        with open_bytes(path) as fh:
            for _ in range(HEAD_LINES):
                line = fh.readline()
                if not line:
                    return None
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                usage = rec.get("usage") if isinstance(rec, dict) else None
                if isinstance(usage, dict) and any(usage.get(k) for k in _TOKEN_KEYS):
                    return usage
    except OSError:
        return None
    return None


def _run_dirs(home: Path) -> list[tuple[str, Path]]:
    """(slug, run dir) for every retained top-level run under a home — never a child run, whose
    first write is not a gap between FIRES.
    """
    out: list[tuple[str, Path]] = []
    try:
        dirs = sorted(p for p in home.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        return out
    for d in dirs:
        try:
            out.extend((d.name, run) for run in sorted((d / "runs").iterdir()) if run.is_dir())
        except OSError:
            continue
    return out


def _fires(home: Path) -> list[tuple[str, str, dict | None]]:
    """(slug, run ts, first usage) for every retained run, each transcript read once per change.
    The usage is SHARED: treat it as immutable.
    """
    table = _FIRST_USAGE.setdefault(str(home), {})
    out = []
    live = set()
    for slug, run in _run_dirs(home):
        path = run / "transcript.jsonl"
        live.add(str(path))
        out.append((slug, run.name, memo.stat_memoized(
            f"cache-gap:{home}", table, str(path), memo.fingerprint([path]),
            partial(_read_first_usage, path))))
    for gone in set(table) - live:
        table.pop(gone, None)       # run dirs come and go with retention
    return out


def cache_gap(server: ServerConfig) -> dict:
    """The cold-start premium per routine and conversation, for the Stats page:
    `{"by_routine": {slug: row}, "totals": row, "rows": n}`, the dearest first (`_Gap.row`).
    """
    by_routine: dict[str, _Gap] = {}
    for home in (server.routines_home, server.conversations_home):
        for slug, ts, usage in _fires(home):
            by_routine.setdefault(slug, _Gap()).count(usage, ts, server.routines_home)
    totals = _Gap()
    for gap in by_routine.values():
        totals.add(gap)
    ordered = sorted(by_routine.items(), key=lambda kv: -kv[1].premium_usd)
    return {"by_routine": {slug: gap.row() for slug, gap in ordered},
            "totals": totals.row(), "rows": len(ordered)}
