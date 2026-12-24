"""Usage statistics aggregation — time, tokens, cost and prompt-cache traffic rolled up
across every run in the routines AND conversations homes, sliced by routine, model,
endpoint, day, kind, and run-state. Cache reads and WRITES are both carried on every
slice: the ratio between them is the only reading that distinguishes a healthy
append-only run from one re-writing its whole conversation every turn (see
`endpoints.usage.cache_read_share`), and a slice is where a single bad endpoint shows.

The filesystem (each run's status.json) is the source of truth: no database, and the
roll-up itself is recomputed on every call — a routine dropped in appears on the next one,
one deleted disappears. What IS cached is each input, behind a stat fingerprint of the file
it comes from: the registry's per-run memo means 800 status files cost two stats each
rather than a parse each (`registry.read_run`), and the two git-backed slices beside this
one cache their own halves on a reflog (`recipe_size._baseline_chars` per routine repo,
`util_stats._git_dates` for the library). Nothing here is cached longer than its source is
unchanged.

Powers the Stats tab (/api/stats). Kept a pure function of a ServerConfig so it is fully
unit-testable without a running server.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import UTC, date, datetime

from rsched.config import ServerConfig, role_default_model
from rsched.endpoints import EndpointError, EndpointRegistry
from rsched.runs import registry

# a detached background task's slug (`bg-<owner>-<hex8>`) → its owner, so spend lands on
# the conversation the user actually launched, not on a transient id
_BG_SLUG = re.compile(r"bg-(.+)-[0-9a-f]{8}")

# run-state buckets rolled into a single success/failure health read for the tab
_OK_STATES = {"finished"}
_BAD_STATES = {"failed", "aborted"}


def _empty() -> dict:
    return {"runs": 0, "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0,
            "tokens_cache_write": 0, "cost": 0.0, "notional": 0.0, "elapsed_s": 0}


def _add(acc: dict, usage: dict, elapsed_s) -> None:
    acc["runs"] += 1
    acc["tokens_in"] += int((usage or {}).get("in") or 0)
    acc["tokens_out"] += int((usage or {}).get("out") or 0)
    # prompt-cache reads (~0.1x price) — separate so cache hit rates are visible
    acc["tokens_cached"] += int((usage or {}).get("cached_in") or 0)
    # …and WRITES (~1.25x), which is the half that makes the reads readable. A collapsed
    # cache still reports reads (the static prefix keeps hitting) while re-writing the whole
    # conversation every turn, so a reads-only column shows a healthy-looking number for a
    # 12.5x bill. Carried on every slice: the September 2026 regression was one ENDPOINT
    # going bad, which is invisible in a total and obvious in a per-endpoint ratio.
    acc["tokens_cache_write"] += int((usage or {}).get("cache_write") or 0)
    if (usage or {}).get("cost"):
        acc["cost"] = round(acc["cost"] + float(usage["cost"]), 6)
    # what the run would cost at list price (endpoints/catalog/prices.py) — the figure a
    # subscription transport, whose `cost` is always 0.0, still has
    if (usage or {}).get("notional"):
        acc["notional"] = round(acc["notional"] + float(usage["notional"]), 6)
    acc["elapsed_s"] += int(elapsed_s or 0)


def _run_day(ts: str) -> str:
    """A run dir name is `YYYYMMDD-HHMMSS`; the day is its date part. A pure string
    reformat of the run-ts dir name (ALWAYS UTC, by ids.run_ts design — so by_day
    buckets are UTC days; the tab labels a day, not a local midnight boundary).
    """
    raw = str(ts)[:8]
    try:
        return date(int(raw[:4]), int(raw[4:6]), int(raw[6:8])).isoformat()
    except ValueError:
        return "unknown"


def _run_ref(recorded: str, main_ref) -> tuple[str, str]:
    """(endpoint, model) attribution for one run. status.json's `model` is the engine's
    resolved `<endpoint>/<model>` for that run — authoritative, it survives a mid-run
    switch_model. Any value WITHOUT an endpoint separator — empty (a run that died before
    its first resolution, or a pre-field run still inside retention) or a bare model name —
    falls back to the routine's main ref (F287: the fallback keys on the missing "/",
    not on emptiness).
    """
    endpoint, sep, model = recorded.partition("/")
    if sep:
        return endpoint, model
    return (main_ref.endpoint if main_ref else "unknown",
            main_ref.model if main_ref else "unknown")


def monthly_spend(server: ServerConfig) -> dict:
    """Per-routine tokens/cost per calendar month — the answer to "what does this routine
    cost me and is it growing". Source: the durable workflow-usage stream (run dirs fall to
    retention; the stream survives), top-level entries only (depth 0 — a parent's usage
    already folds its children in), one per RUN (`usage_runs`: a continued run's legs are
    one run with their spend summed and its cumulative `referrals` read once, filed under
    the month its newest leg ended). Detached background tasks are attributed to their owner
    conversation, and a routine archived and created again keeps its runs under the archive's
    name (fleet/incarnations.py) — the new routine's row is its own. Shape:
    {"months": [...asc], "by_routine": {slug: {month: {runs, tokens, volume, notional, cost,
    referrals}}}} — routines sorted by latest-month VOLUME (the whole context the model
    processed), descending: `tokens` leaves the prompt cache out and `cost` is 0.0 on a
    subscription, so neither ranks what a routine costs; `notional` is the list-price dollar
    figure where one was recorded (usage_stream.py), shown beside it, never ranked on.
    """
    from rsched.fleet.incarnations import resolver
    from rsched.runs.usage_stream import usage_runs

    months: set[str] = set()
    by_routine: dict[str, dict[str, dict]] = defaultdict(dict)
    name_of = resolver(server.routines_home)     # an archived routine is its own row
    for rec in usage_runs(server.routines_home):
        if rec.get("depth"):
            continue
        month = str(rec.get("ts") or "")[:7]
        if len(month) != 7:
            continue
        slug = str(rec.get("routine") or "?")
        slug = m.group(1) if (m := _BG_SLUG.fullmatch(slug)) else (name_of(rec) or "?")
        try:   # compute BEFORE folding: one malformed record (tokens as a dict, a
            tokens = int(rec.get("tokens") or 0)          # stray string cost) is skipped
            volume = int(rec.get("volume") or 0)          # whole, like unparseable JSON —
            notional = float(rec.get("notional_cost") or 0.0)   # never a 500 on the
            cost = float(rec.get("cost") or 0.0)          # dashboard
            referrals = int(rec.get("referrals") or 0)
        except (TypeError, ValueError):
            continue
        months.add(month)
        cell = by_routine[slug].setdefault(month, {"runs": 0, "tokens": 0, "volume": 0,
                                                   "notional": 0.0, "cost": 0.0,
                                                   "referrals": 0})
        cell["runs"] += 1
        cell["tokens"] += tokens
        cell["volume"] += volume
        cell["notional"] = round(cell["notional"] + notional, 6)
        cell["cost"] = round(cell["cost"] + cost, 6)
        cell["referrals"] += referrals
    latest = max(months) if months else ""

    ordered = sorted(by_routine.items(),
                     key=lambda kv: kv[1].get(latest, {}).get("volume", 0), reverse=True)
    return {"months": sorted(months), "by_routine": dict(ordered)}


def _role_ref(reg, server: ServerConfig, cfg, role: str):
    """The resolved ModelRef one of a routine's roles actually runs on, or None.

    The routine's own name for the role, else the instance default for THAT role
    (`config.base.role_default_model`) — the same precedence `EndpointRegistry.for_model_chain`
    applies, read through the one function so this readout cannot drift from the engine.
    """
    name = (cfg.models or {}).get(role) or role_default_model(server, role)[0]
    try:
        return reg.resolve(name)[1] if name else None
    except EndpointError:
        return None


def aggregate(server: ServerConfig, *, now: datetime | None = None) -> dict:
    """Walk both homes and roll up usage into every slice the Stats tab renders."""
    homes = [("routine", server.routines_home), ("conversation", server.conversations_home)]
    totals = _empty()
    by_routine: dict[str, dict] = {}
    by_model: dict[str, dict] = defaultdict(_empty)
    by_endpoint: dict[str, dict] = defaultdict(_empty)
    by_day: dict[str, dict] = defaultdict(_empty)
    by_kind = {"routine": _empty(), "conversation": _empty()}
    by_state: dict[str, int] = defaultdict(int)

    runs: list[dict] = []   # per-run records — the raw series the configurable charts slice
    reg = EndpointRegistry(server)

    for kind, home in homes:
        catalog = registry.scan(server, home)
        for slug, info in catalog.items():
            # the engine's own role resolution (EndpointRegistry.for_model_chain): a routine
            # that leaves a role unset runs the instance default for it — `system_model`, or
            # `system_tool_call_model` for `tool_call` once the operator sets one (D230,
            # config.base.role_default_model). Resolve the catalog NAME to a ModelRef so
            # _run_ref can attribute legacy runs whose status.json lacks the model, and so the
            # per-routine row can report the main/tool_call PAIR: it resolved `main` alone, so
            # the pair read identical however the instance was configured.
            main_ref = _role_ref(reg, server, info.cfg, "main")
            tool_ref = _role_ref(reg, server, info.cfg, "tool_call")
            racc = _empty()
            for r in info.runs:
                endpoint, model = _run_ref(r.model, main_ref)
                _add(totals, r.usage, r.elapsed_s)
                _add(racc, r.usage, r.elapsed_s)
                _add(by_model[model], r.usage, r.elapsed_s)
                _add(by_endpoint[endpoint], r.usage, r.elapsed_s)
                _add(by_day[_run_day(r.ts)], r.usage, r.elapsed_s)
                _add(by_kind[kind], r.usage, r.elapsed_s)
                by_state[r.state] = by_state.get(r.state, 0) + 1
                runs.append({"day": _run_day(r.ts), "routine": slug, "kind": kind,
                             "state": r.state, "model": model, "endpoint": endpoint,
                             "tokens_in": int((r.usage or {}).get("in") or 0),
                             "tokens_out": int((r.usage or {}).get("out") or 0),
                             "tokens_cached": int((r.usage or {}).get("cached_in") or 0),
                             "tokens_cache_write": int((r.usage or {}).get("cache_write") or 0),
                             "cost": float((r.usage or {}).get("cost") or 0.0),
                             "notional": float((r.usage or {}).get("notional") or 0.0),
                             "elapsed_s": int(r.elapsed_s or 0)})
            if info.runs:
                by_routine[slug] = {
                    **racc, "kind": kind,
                    "endpoint": main_ref.endpoint if main_ref else "unknown",
                    "model": main_ref.model if main_ref else "unknown",
                    # the PAIR (D230): equal values mean this routine's cheap turns run the
                    # model its expensive ones do, so a `role_swap: cheap` saves nothing
                    "tool_call_endpoint": tool_ref.endpoint if tool_ref else "unknown",
                    "tool_call_model": tool_ref.model if tool_ref else "unknown"}

    def _tok(d: dict) -> int:
        # the WHOLE context volume — fresh, output, cache reads and writes: ranking by fresh +
        # output alone put a routine re-reading 40M cached tokens a run below one spending 1M
        return (d["tokens_in"] + d["tokens_out"] + d["tokens_cached"]
                + d["tokens_cache_write"])

    ok = sum(v for k, v in by_state.items() if k in _OK_STATES)
    bad = sum(v for k, v in by_state.items() if k in _BAD_STATES)
    graded = ok + bad
    return {
        "generated": (now or datetime.now(UTC)).isoformat(),
        "totals": {**totals,
                   "routines": sum(1 for v in by_routine.values() if v["kind"] == "routine"),
                   "conversations": sum(1 for v in by_routine.values()
                                        if v["kind"] == "conversation"),
                   "success_rate": round(ok / graded, 4) if graded else None},
        "by_routine": dict(sorted(by_routine.items(), key=lambda kv: _tok(kv[1]), reverse=True)),
        "by_model": dict(sorted(by_model.items(), key=lambda kv: _tok(kv[1]), reverse=True)),
        "by_endpoint": dict(sorted(by_endpoint.items(), key=lambda kv: _tok(kv[1]), reverse=True)),
        "by_day": dict(sorted(by_day.items())),
        "by_kind": by_kind,
        "by_state": dict(by_state),
        # per-run records (bounded by retention: keep_runs per routine) — the Stats tab's
        # configurable charts bucket these client-side by any dimension × metric
        "runs": sorted(runs, key=lambda r: r["day"]),
    }
