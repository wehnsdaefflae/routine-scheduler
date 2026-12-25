"""Usage across every retained run of the routines AND conversations homes — time, tokens, cost
and prompt-cache traffic by routine, model, endpoint, day, kind and run state.

The disk is the source of truth and the roll-up is recomputed on every call; only its inputs are
cached, each behind the stat fingerprint of the file it comes from (`registry.scan`). Every slice
carries cache reads AND writes: a collapsed cache still reports reads while it re-writes the whole
conversation each turn, so reads alone show a healthy number for a broken run.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, date, datetime

from rsched.config import ServerConfig, role_default_model
from rsched.config.models import ModelRef
from rsched.config.routine import RoutineConfig
from rsched.endpoints import EndpointError, EndpointRegistry
from rsched.endpoints.usage import TOKEN_KEYS
from rsched.runs import registry
from rsched.runs.registry import RunInfo

#: The run states the success rate grades; every other state is no verdict yet.
_OK_STATES = frozenset({"finished"})
_BAD_STATES = frozenset({"failed", "aborted"})


def _empty() -> dict:
    return {"runs": 0, "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0,
            "tokens_cache_write": 0, "cost": 0.0, "notional": 0.0, "unpriced_runs": 0,
            "elapsed_s": 0}


def _measures(run: RunInfo) -> dict:
    """One run's own numbers, under the names every slice sums. `notional` is the run at list
    price — the figure a subscription transport, whose `cost` is always 0.0, still has. A run
    that used tokens at no recorded price adds 0 to it and 1 to `unpriced_runs`; a run on a free
    route adds 0 to both.
    """
    usage = run.usage
    used = any(usage.get(key) for key in TOKEN_KEYS)
    return {"tokens_in": int(usage.get("in") or 0),
            "tokens_out": int(usage.get("out") or 0),
            "tokens_cached": int(usage.get("cached_in") or 0),
            "tokens_cache_write": int(usage.get("cache_write") or 0),
            "cost": float(usage.get("cost") or 0.0),
            "notional": float(usage.get("notional") or 0.0),
            "unpriced_runs": int(used and usage.get("notional") is None),
            "elapsed_s": int(run.elapsed_s or 0)}


def _add(acc: dict, measures: dict) -> None:
    acc["runs"] += 1
    for name, value in measures.items():
        acc[name] = round(acc[name] + value, 6)     # an int stays an int


def _volume(acc: dict) -> int:
    """The WHOLE context a slice processed, which is what slices rank by: fresh and output
    tokens alone would rank a routine re-reading a huge cache below a small uncached one.
    """
    return (acc["tokens_in"] + acc["tokens_out"] + acc["tokens_cached"]
            + acc["tokens_cache_write"])


def _by_volume(slices: dict[str, dict]) -> dict[str, dict]:
    return dict(sorted(slices.items(), key=lambda kv: _volume(kv[1]), reverse=True))


def _run_day(ts: str) -> str:
    """The UTC day of a run dir name (`ids.run_ts`), or "unknown"."""
    try:
        return date(int(ts[:4]), int(ts[4:6]), int(ts[6:8])).isoformat()
    except ValueError:
        return "unknown"


def _names(ref: ModelRef | None) -> tuple[str, str]:
    """(endpoint, model) of a resolved ref, "unknown" for none."""
    return (ref.endpoint, ref.model) if ref else ("unknown", "unknown")


def _run_names(recorded: str, main_ref: ModelRef | None) -> tuple[str, str]:
    """(endpoint, model) one run is attributed to: the `<endpoint>/<model>` its status.json
    recorded, which survives a mid-run switch. A value naming no endpoint — empty, from a run
    that died before resolving one, or a bare model — falls back to the routine's `main`.
    """
    endpoint, sep, model = recorded.partition("/")
    return (endpoint, model) if sep else _names(main_ref)


def _role_ref(reg: EndpointRegistry, server: ServerConfig, cfg: RoutineConfig,
              role: str) -> ModelRef | None:
    """What one of a routine's roles actually runs on, or None: its own name for the role, else
    the instance default for it — `EndpointRegistry.for_model_chain`'s precedence, through the
    same function, so this readout cannot drift from the engine.
    """
    name = cfg.models.get(role) or role_default_model(server, role)[0]
    try:
        return reg.resolve(name)[1] if name else None
    except EndpointError:
        return None


def aggregate(server: ServerConfig, *, now: datetime | None = None) -> dict:
    """Every slice the Stats tab renders. `runs` are the per-run records behind them (bounded by
    retention), which the configurable charts bucket client-side by any dimension and metric.
    """
    totals = _empty()
    by_routine: dict[str, dict] = {}
    by_model: dict[str, dict] = defaultdict(_empty)
    by_endpoint: dict[str, dict] = defaultdict(_empty)
    by_day: dict[str, dict] = defaultdict(_empty)
    by_kind = {"routine": _empty(), "conversation": _empty()}
    by_state: Counter[str] = Counter()
    runs: list[dict] = []
    reg = EndpointRegistry(server)

    for kind, home in (("routine", server.routines_home),
                       ("conversation", server.conversations_home)):
        for slug, info in registry.scan(server, home).items():
            if not info.runs:
                continue
            main_ref = _role_ref(reg, server, info.cfg, "main")
            own = _empty()
            for run in info.runs:
                endpoint, model = _run_names(run.model, main_ref)
                day, measures = _run_day(run.ts), _measures(run)
                for acc in (totals, own, by_model[model], by_endpoint[endpoint], by_day[day],
                            by_kind[kind]):
                    _add(acc, measures)
                by_state[run.state] += 1
                runs.append({"day": day, "routine": slug, "kind": kind, "state": run.state,
                             "model": model, "endpoint": endpoint, **measures})
            endpoint, model = _names(main_ref)
            # The PAIR: equal values mean this routine's cheap turns run the model its expensive
            # ones do, so a `role_swap: cheap` saves nothing.
            tool_endpoint, tool_model = _names(_role_ref(reg, server, info.cfg, "tool_call"))
            by_routine[slug] = {**own, "kind": kind, "endpoint": endpoint, "model": model,
                                "tool_call_endpoint": tool_endpoint,
                                "tool_call_model": tool_model}

    ok = sum(by_state[state] for state in _OK_STATES)
    graded = ok + sum(by_state[state] for state in _BAD_STATES)
    kinds = Counter(row["kind"] for row in by_routine.values())
    return {
        "generated": (now or datetime.now(UTC)).isoformat(),
        "totals": {**totals, "routines": kinds["routine"], "conversations": kinds["conversation"],
                   "success_rate": round(ok / graded, 4) if graded else None},
        "by_routine": _by_volume(by_routine),
        "by_model": _by_volume(by_model),
        "by_endpoint": _by_volume(by_endpoint),
        "by_day": dict(sorted(by_day.items())),
        "by_kind": by_kind,
        "by_state": dict(by_state),
        "runs": sorted(runs, key=lambda r: r["day"]),
    }
