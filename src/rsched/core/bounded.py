"""Work that touches folders the engine does not know, held to a time it cannot exceed.

A folder a run was granted may lie on a network share, where one listing can take minutes and one
whose server is gone never answers. A clock read BETWEEN two entries does not end such a call, so
the work gets a thread of its own and the caller stops waiting for it.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable


def within_seconds[T](seconds: float, work: Callable[[Callable[[], bool]], T]) -> T | None:
    """What `work` returns, or None when it has not ended after `seconds`. What it raises is raised
    here.

    `work` is given `expired`, and a loop in it asks that at every step: an abandoned thread then
    ends at the next answer it gets. A result that arrives after the time is None too, so a loop
    that stopped early never passes for one that got to the end.
    """
    deadline = time.monotonic() + seconds
    results: list[T] = []
    faults: list[BaseException] = []

    def run() -> None:
        try:
            results.append(work(lambda: time.monotonic() >= deadline))
        except BaseException as exc:   # handed to the caller, whose thread it belongs in
            faults.append(exc)

    worker = threading.Thread(target=run, name="bounded-work", daemon=True)
    worker.start()
    worker.join(seconds)
    if faults:
        raise faults[0]
    if worker.is_alive() or time.monotonic() >= deadline:
        return None
    return results[0]
