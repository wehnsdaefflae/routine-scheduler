"""One run's PHASES as the rail shows them: the routine's phase graph with the phase its latest
run is in, and what each phase of one run cost.

The graph's nodes come from the recipe (`library/stages.py`). The live phase is the stage module
the run last READ, stamped by the engine; a recipe's own `state/phase.json` never drives it.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core import memo, paths
from rsched.core.stamps import instant
from rsched.library.stages import stage_phases
from rsched.runs.transcript import read_events


def phase_graph(routine_dir: Path) -> dict:
    """`{phases: [{name, desc}], current}`. `current` is the RAW recorded phase: matching it to
    a node loosely is the client's rendering decision.
    """
    return {"phases": stage_phases(routine_dir), "current": _current_phase(routine_dir)}


def _current_phase(routine_dir: Path) -> str:
    """The phase in the latest run's `status.json`; "" when there is none to read."""
    try:
        latest = max((p for p in (routine_dir / "runs").iterdir()
                      if p.is_dir() and (p / "status.json").is_file()), default=None)
    except OSError:
        return ""
    if latest is None:
        return ""
    data = paths.read_json(latest / "status.json")
    return str(data.get("phase") or "") if isinstance(data, dict) else ""


def phase_stats(run_dir: Path) -> list[dict]:
    """Per phase of one run, in first-seen order: turns, tokens (in + out), reported cost,
    wall-clock seconds and `first_turn`, where the phase begins — None when the transcript
    numbers no action under it, so the page draws no link to a turn that is not there.

    The empty-string phase holds the turns before the run first read a stage module.
    """
    transcript = run_dir / "transcript.jsonl"
    return memo.memoized(f"phases:{run_dir}", [transcript, run_dir / "transcript.jsonl.gz"],
                         lambda: _phase_stats(transcript))


def _phase_stats(transcript: Path) -> list[dict]:
    """The fold behind `phase_stats`. A turn's wall-clock is the gap from the previous event;
    the gaps after an action, its dispatch, belong to that action's phase.
    """
    events, _ = read_events(transcript)
    stats: dict[str, dict] = {}
    prev_ts = None
    last_cell = None
    for ev in events:
        t = instant(ev.get("ts"))
        if ev.get("type") == "assistant_action":
            name = str(ev.get("phase") or "")
            cell = stats.setdefault(name, {"phase": name, "turns": 0, "tokens": 0,
                                           "cost": 0.0, "elapsed_s": 0, "first_turn": None})
            usage = ev.get("usage") or {}
            # a chained action is another action of the SAME turn; the whole reply's usage is
            # booked on its first action
            if not ev.get("chained"):
                cell["turns"] += 1
            if cell["first_turn"] is None:
                turn = ev.get("turn")
                cell["first_turn"] = int(turn) if isinstance(turn, int) else None
            cell["tokens"] += int(usage.get("in") or 0) + int(usage.get("out") or 0)
            cell["cost"] = round(cell["cost"] + float(usage.get("cost") or 0.0), 6)
            if t is not None and prev_ts is not None:
                cell["elapsed_s"] += max(0, int((t - prev_ts).total_seconds()))
            last_cell = cell
        elif last_cell is not None and t is not None and prev_ts is not None:
            last_cell["elapsed_s"] += max(0, int((t - prev_ts).total_seconds()))
        if t is not None:
            prev_ts = t
    return list(stats.values())
