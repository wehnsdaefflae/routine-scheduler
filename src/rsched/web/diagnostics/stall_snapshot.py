"""One stall snapshot: what the file says, when a request owes one, where the files land and how
many are kept. `stall_watch` decides when to look and does the write.

A snapshot is a file and not a health event: it is evidence, not blocked work, and the slow row
that points at it by name (`slow_requests`) has no room for a thread dump.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.web.system import threadreport

#: Where a snapshot lands, under `<routines_home>/.control/`.
SAMPLES_DIR = "slow-samples"

#: The ring: how many snapshots are kept, so a daemon stalling all night cannot fill the disk.
SAMPLE_KEEP = 20

#: How many requests a snapshot lists as waiting.
WAITING_KEEP = 50

#: Why a snapshot was taken: a stall's first reading, or a later one of the same request.
WHY_FIRST = "a request crossed the slow threshold and was STILL in flight"
WHY_FOLLOW_UP = ("a request ALREADY sampled was STILL in flight much later — this is the same "
                 "request, read again")

#: "Read at no threshold yet". Below every real threshold: zero is one, since the floor is
#: configurable.
NEVER_READ = -1.0


@dataclass(eq=False)
class InFlight:
    """One request being served, and what has been read of it so far."""

    method: str
    path: str
    started: float                 # time.monotonic()
    read_at: float = NEVER_READ    # the highest threshold it was read at
    sample: str = ""               # the first snapshot it is listed in

    def as_row(self, now: float) -> dict:
        return {"method": self.method, "path": self.path,
                "elapsed_s": round(now - self.started, 2)}


def owed(waited: float, taken: float, thresholds: Sequence[float]) -> float | None:
    """The highest threshold a request is newly over, or None when it owes no reading.

    `taken` is the threshold it was last read at, never how long it had waited then: an elapsed
    time would satisfy every threshold below it. None and not 0.0 for "nothing owed", because a
    zero floor is a real threshold.
    """
    for step in sorted(thresholds, reverse=True):
        if waited >= step > taken:
            return step
    return None


def body(now: float, trigger: InFlight, live: Iterable[InFlight], slow_request_s: float, state,
         *, follows: str = "") -> dict:
    """One snapshot: the trigger, every request waiting (longest first), and both thread pools.

    `follows` names the earlier snapshot of the same request, so a follow-up reading joins it
    into a span instead of standing as an unrelated stack.
    """
    waiting = sorted((r.as_row(now) for r in live), key=lambda row: -row["elapsed_s"])
    out = {"ts": now_iso(),
           "why": WHY_FOLLOW_UP if follows else WHY_FIRST,
           "trigger": trigger.as_row(now),
           "slow_request_s": float(slow_request_s),
           "waiting": waiting[:WAITING_KEEP],
           "report": threadreport.thread_report(state)}
    if follows:
        out["follows"] = follows
    return out


def prune(d: Path, keep: int) -> None:
    """Keep the newest `keep` snapshots. The names sort chronologically by construction."""
    try:
        files = sorted(d.glob("*.json"))
    except OSError:
        return
    for stale in files[:max(0, len(files) - keep)]:
        with contextlib.suppress(OSError):
            stale.unlink()
