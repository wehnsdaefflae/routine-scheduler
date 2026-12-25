"""A run's CHILD RUNS as the rail's tree shows them, each with its own children nested.

A child is a run of its own under `sub/<n>/`. The parent's transcript says who it is and how it
ended; while it still runs, its turns and tokens are summed from its own transcript.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core import memo
from rsched.runs.transcript import read_events

#: What a child's finish summary is cut to in its row.
SUMMARY_CHARS = 280


def build_tree(run_dir: Path) -> list[dict]:
    """The run's direct children in the order they started, their own children nested: `{n, label,
    workflow, mode, budget, state, turns, usage, summary, start_turn, children}`.

    `mode` is the child's kind verbatim from `child_start` (sequential, parallel, or oversight for
    a ladder's rung); `state` is running, or the status it ended with; `start_turn` is the
    PARENT's turn that started it, None when no numbered action precedes it.

    Memoized per level on that subtree's transcripts, so a poll of a live run re-reads only the
    levels still growing.
    """
    return memo.memoized(f"tree:{run_dir}", memo.transcript_paths(run_dir),
                         lambda: _build_tree(run_dir))


def _build_tree(run_dir: Path) -> list[dict]:
    events, _ = read_events(run_dir / "transcript.jsonl")
    nodes: dict[int, dict] = {}
    turn: int | None = None
    for ev in events:
        p = ev.get("payload") or {}
        n = p.get("n")
        etype = ev.get("type")
        if etype == "assistant_action" and isinstance(ev.get("turn"), int):
            turn = ev["turn"]
        elif etype == "child_start" and isinstance(n, int):
            # `child_start` carries no turn: it is a side effect of the action before it
            nodes[n] = {"n": n, "label": p.get("label"), "workflow": p.get("workflow"),
                        "mode": p.get("mode", "parallel"), "budget": p.get("budget") or {},
                        "state": "running", "turns": 0, "usage": {}, "summary": "",
                        "start_turn": turn, "children": []}
        elif etype == "child_end" and n in nodes:
            node = nodes[n]
            node["state"] = p.get("status") or "?"
            node["turns"] = p.get("turns") or 0
            node["usage"] = p.get("usage") or {}
            node["summary"] = (p.get("summary") or "")[:SUMMARY_CHARS]
    for n, node in nodes.items():
        sub_dir = run_dir / "sub" / str(n)
        if not sub_dir.is_dir():
            continue
        if node["state"] == "running":
            node["turns"], node["usage"] = _live_stats(sub_dir)
        node["children"] = build_tree(sub_dir)
    return list(nodes.values())


def _live_stats(sub_dir: Path) -> tuple[int, dict]:
    """A running child's turns and token usage so far, from its own transcript."""
    events, _ = read_events(sub_dir / "transcript.jsonl")
    turns = 0
    usage = {"in": 0, "out": 0}
    for ev in events:
        if ev.get("type") == "assistant_action":
            turns = ev.get("turn", turns)
            spent = ev.get("usage") or {}
            usage["in"] += int(spent.get("in", 0) or 0)
            usage["out"] += int(spent.get("out", 0) or 0)
    return turns, usage
