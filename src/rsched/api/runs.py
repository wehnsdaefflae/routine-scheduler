"""What runs left behind, read with the scheduler's own readers: a script that parses these files
itself counts differently from the console sooner or later.
"""

from __future__ import annotations

from pathlib import Path

from rsched.config import ServerConfig
from rsched.health import stream as health_stream
from rsched.measures import frictions, overhead, run_health
from rsched.measures.changes import signals
from rsched.readmodels.costs import cache_gap as cache_gap_model
from rsched.runs import usage_stream

from .access import require_listable, require_readable


def run_events(run_dir: Path) -> list[dict] | None:
    """Every event of one run's transcript, oldest first, plain or rotated; None when the run has
    no transcript. Raises PermissionError when it has one this script may not read.
    """
    transcript = Path(run_dir) / "transcript.jsonl"
    on_disk = transcript if transcript.exists() else transcript.with_suffix(".jsonl.gz")
    require_readable(on_disk)
    events = frictions.recorded_events(Path(run_dir))
    return None if events is None else list(events)


def classify_action(action: dict, observation: dict | None, routine_dir: Path | str,
                    run_ts: str = "") -> str:
    """What one action went to: TASK, PROCESS, FRICTION or BY_RULE. `action` and `observation` are
    the payloads of the transcript's events; `run_ts` is the run directory's name, which tells a
    child's work from the routine's old runs.
    """
    return overhead.classify(action, observation, str(routine_dir), run_ts)


def run_overhead(run_dir: Path, routine_dir: Path) -> dict | None:
    """One run's four bucket counts and its `process_share`, which `OVERHEAD_THRESHOLD` judges;
    None when it has no transcript or took no action.
    """
    events = run_events(run_dir)
    return None if events is None else overhead.from_events(events, routine_dir)


def run_frictions(run_dir: Path) -> dict[str, int] | None:
    """What went wrong in one run, by signature (`script:<name>`, `edit_miss`, `unmet:d2`, …) with
    how often; None when it has no transcript.
    """
    # deferred: the finish ladder brings the engine's whole action layer with it, a second of
    # start-up no other reader needs
    from rsched.engine.finish.rungs import RUNG_KEYS

    events = run_events(run_dir)
    return None if events is None else frictions.from_events(events, RUNG_KEYS)


def usage_runs(routines_home: Path) -> list[dict]:
    """The instance's usage stream, one record per run and child run, oldest first: status, turns,
    tokens, cost, quality. It outlives the run directories. Raises PermissionError when this
    script may not read it.
    """
    require_readable(usage_stream.stream_path(routines_home))
    return [dict(run) for run in usage_stream.usage_runs(routines_home)]


def routine_health(server: ServerConfig, routine_dir: Path) -> dict:
    """A routine's runs by recipe version, whether its newest version or its newest runs regressed,
    and how its partial runs ended. Raises PermissionError when this script may not read the
    routine's folder or the instance's usage or health stream.
    """
    require_listable(Path(routine_dir))
    require_readable(usage_stream.stream_path(server.routines_home))
    require_readable(health_stream.stream_path(server.routines_home))
    return run_health.routine_health(server, Path(routine_dir), Path(routine_dir).name)


def cache_gap(server: ServerConfig) -> dict:
    """What a prompt cache that went cold between two fires cost, per routine and conversation:
    `by_routine` (the dearest first), `totals` and `rows`. A run whose transcript this script may
    not read is counted `undetermined`. Raises PermissionError when it may not list one of the two
    homes or a `runs/` folder in them, where a routine would silently be missing.
    """
    for home in (server.routines_home, server.conversations_home):
        require_listable(home)
        for runs in sorted(home.glob("[!.]*/runs")):
            require_listable(runs)
    return cache_gap_model.cache_gap(server)


def judge_change(before: list[dict], after: list[dict]) -> dict:
    """Did a change help? The runs before it against the runs after it, both from `usage_runs`:
    a verdict per signal (`SIGNALS`) and one per dimension — `better`, `worse`, `mixed`, `same`.
    """
    return signals.judge([signals.run_signals(run) for run in before],
                         [signals.run_signals(run) for run in after])
