"""One run as a table row, with the resume window its turn count belongs to."""

from __future__ import annotations

from rsched.runs.registry import RunInfo


def run_row(info: RunInfo) -> dict:
    """The row a run list shows. `turn` counts the whole run while `max_turns` bounds one resume
    window, so a run that resumed names that window beside it; `window` is None for every other.
    """
    base, ceiling = int(info.base_turn or 0), int(info.max_turns or 0)
    window = None
    if base > 0 and ceiling > 0:
        window = {"base_turn": base, "turns": int(info.turn) - base, "max_turns": ceiling}
    return {"run_id": info.run_id, "ts": info.ts, "state": info.state,
            "summary": info.summary[:200], "turn": info.turn, "usage": info.usage,
            "elapsed_s": info.elapsed_s, "window": window}
