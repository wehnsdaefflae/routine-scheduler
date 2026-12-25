"""Tail a run's LLM sidecar into the daemon.

An engine process cannot reach the daemon's bus, so it appends each model call's lifecycle records
to `llm-tasks.jsonl` in its run dir (`endpoints.instrument.FileSink`); this forwards them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

from rsched.runs.transcript import read_events

#: Between two reads of the sidecar.
POLL_S = 0.5


async def tail_llm_sidecar(run_dir: Path, on_record: Callable[[dict], None]) -> None:
    """Hand every record to `on_record`, in order, until cancelled — then once more what the engine
    wrote just before it exited, so the run's last calls are not lost.
    """
    path = run_dir / "llm-tasks.jsonl"
    offset = 0
    try:
        while True:
            try:
                events, offset = await asyncio.to_thread(read_events, path, offset)
            except UnicodeDecodeError:
                # A read during a write can stop inside a multi-byte character. The offset has
                # not moved, so the next poll reads the record whole.
                events = []
            for rec in events:
                on_record(rec)
            await asyncio.sleep(POLL_S)
    finally:
        try:
            events, _ = read_events(path, offset)
            for rec in events:
                on_record(rec)
        except Exception:
            pass
