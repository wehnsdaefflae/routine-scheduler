"""One PAGE of a line stream — which lines a read returns, and how the observation reports them.

Shared by read_file and memory_read, so a file, a listing, a converted document and a memory note
all page with the same arguments. The stream is read once and never held whole. A negative
`start_line` counts from the END; a `max_lines` over `MAX_LINES` is served at the cap and SAID to
be, never refused.
"""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING

from rsched.engine.observations.truncation import OBS_CAP_CHARS

if TYPE_CHECKING:
    from collections.abc import Iterable

DEFAULT_LINES = 200
MAX_LINES = 500


def page(rel_path: str, lines: Iterable[str], action: dict, *,
         default_lines: int = DEFAULT_LINES) -> tuple[dict, int]:
    """The page of `lines` the action's `start_line` / `max_lines` / `start_char` ask for, as
    `(observation, lines selected)` — the count before the character cap cut any.
    """
    start = int(action.get("start_line") or 1)
    asked = int(action.get("max_lines") or 0) or default_lines
    start_char = max(0, int(action.get("start_char") or 0))
    selected, total, first = window(lines, start, asked)
    if start_char and selected:
        # entering the first line part-way: the continuation of a line longer than the cap
        selected = [selected[0][start_char:], *selected[1:]]
    return windowed(rel_path, selected, total, first, asked, start_char), len(selected)


def window(lines: Iterable[str], start: int, asked: int) -> tuple[list[str], int, int]:
    """`(the selected lines, the stream's length, the first line's number)`.

    `start` ≥ 1 is the first line; a negative one counts from the end. The stream is consumed to
    its end for the count, one line in memory at a time (a tail read holds at most `-start`).
    """
    total, size = 0, min(asked, MAX_LINES)
    if start < 0:
        tail: deque[str] = deque(maxlen=-start)
        for line in lines:
            tail.append(line)
            total += 1
        return list(tail)[:size], total, total - len(tail) + 1
    selected: list[str] = []
    for total, line in enumerate(lines, 1):
        if start <= total < start + size:
            selected.append(line)
    return selected, total, start


def windowed(rel_path: str, selected: list[str], total: int, start: int,
             asked: int, start_char: int = 0) -> dict:
    """The selected lines as an observation: whole lines from the HEAD up to the character cap,
    with the exact `start_line` (and, inside a line longer than the cap, `start_char`) that
    continues them — a file read is ordered, so its rest must be reachable IN SEQUENCE.

    `start` is the first line as resolved; `start_char` is where that line was entered.
    """
    end_line = min(start - 1 + min(asked, MAX_LINES), total)
    content = "\n".join(selected)
    truncated = False
    if len(content) > OBS_CAP_CHARS:
        kept: list[str] = []
        used = 0
        for ln in selected:
            if kept and used + len(ln) + 1 > OBS_CAP_CHARS:
                break
            kept.append(ln)
            used += len(ln) + 1
        end_line = start + len(kept) - 1
        core = "\n".join(kept)
        resume = f"start_line={end_line + 1}"
        if len(core) > OBS_CAP_CHARS:
            # one line longer than the cap: its rest is the next page, since resuming at the
            # next LINE would skip it (a one-line minified JSON spill)
            core = core[:OBS_CAP_CHARS]
            resume = f"start_line={start} start_char={start_char + OBS_CAP_CHARS}"
        content = (core + f"\n[... {len(kept)} of {len(selected)} window lines shown (through line "
                   f"{end_line} of {total}); truncated at {OBS_CAP_CHARS} chars — re-read "
                   f"with {resume} to continue in sequence ...]")
        truncated = True
    return {"path": rel_path, "start_line": start,
            **({"start_char": start_char} if start_char else {}),
            **({"max_lines_capped": asked} if asked > MAX_LINES else {}),
            "end_line": end_line, "total_lines": total,
            "content": content, "truncated": truncated}
