"""The stall snapshot itself: what one file says, where the files land, and how many are kept.

A separate responsibility from the watcher that decides WHEN to look (`slowsample`): the
watcher owns the in-flight register, its own off-loop thread and the thresholds; this module
owns the artefact. The split matters because the artefact now has two shapes — the FIRST
reading of a stall and a FOLLOW-UP reading of a request that is still waiting much later —
and both have to be recognisable by the same reader without knowing which clock produced them.

The write itself deliberately stays in `slowsample`, beside the pointer bookkeeping it must not
be separated from: the victims are pointed at a file BEFORE it exists, and a failed write takes
those pointers back, so write-and-point is one step that cannot be split across two modules.

WHY A FILE AND NOT A HEALTH EVENT: `health_vocab.EVENTS` is the registry, and its file is AT the
350-line bar — a new event's mandatory paragraph has nowhere to go, four surfaces would have to
move together, and `readmodels/health_stream.BLOCKED_EVENTS` carries a written-out count pinned
in two docs. None of that buys anything here: a snapshot is not blocked work and no fold counts
it. So it is written as a FILE under `.control/slow-samples/` and the EXISTING slow row points at
it by name (`api_traces.record_slow_request`), because that row's `detail` is capped at 200
characters and is parsed by regex downstream (`_ms`, `_in_flight`) — a thread dump cannot ride in
it, and a pointer costs ~30 characters and breaks no reader.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.web.system import api_debug

#: Where a snapshot lands, under `<routines_home>/.control/` beside the health stream.
SAMPLES_DIR = "slow-samples"

#: The ring. Twenty stalls is more than any diagnosis has ever needed, and the whole point of
#: writing to disk is that the evidence outlives the process — unlike the in-memory deque the
#: slow rows use, which dies with a daemon that restarts several times a week for its releases.
SAMPLE_KEEP = 20

#: How many requests a snapshot lists as waiting.
WAITING_KEEP = 50

#: Why a snapshot was taken, by shape. A reader must be able to tell a stall's first reading
#: from a later one without reconstructing the clock that produced it: the first reading says
#: only that the floor was crossed, while a follow-up is evidence about the SAME request after
#: it has been waiting far longer — which is the only thing that can attribute the seconds a
#: single reading at the floor leaves unmeasured.
WHY_FIRST = "a request crossed the slow threshold and was STILL in flight"
WHY_FOLLOW_UP = ("a request ALREADY sampled was STILL in flight much later — this is the same "
                 "request, read again")


#: "This request has been read at no threshold yet." Below every real threshold, because zero is
#: not available as a sentinel: the floor itself is configurable and the suite sets it to 0.0.
NEVER_READ = -1.0


def owed(waited: float, taken: float, thresholds: tuple[float, ...]) -> float | None:
    """The highest threshold this request is newly over, or None when it owes no reading.

    The whole cadence of the series, as a function of three numbers — no clock, no register, so
    it can be read and tested directly. `taken` is the last threshold the request was READ at
    (`NEVER_READ` for none), never how long it had waited: recording the elapsed wait skips
    every rung below it, so one reading at 9 s would satisfy the 32 s rung too and the long
    stall would go unread again.

    `None` and not `0.0` for "nothing owed": a zero is a REAL threshold here — the suite drives
    the watcher with `slow_request_s = 0.0` to sample without waiting, and a falsy sentinel made
    every such request owe nothing, so the watcher sampled nothing at all.
    """
    for step in sorted(thresholds, reverse=True):
        if waited >= step > taken:
            return step
    return None


def body(now: float, row: dict, live: dict[int, dict], slow_request_s: float, state,
         *, follows: str = "") -> dict:
    """One snapshot: the trigger, every request waiting, and both thread pools.

    `follows` names the earlier snapshot of the same request when this is a follow-up reading,
    so the two readings join into a span instead of standing as two unrelated stacks.
    """
    waiting = sorted(({"method": r["method"], "path": r["path"],
                       "elapsed_s": round(now - r["started"], 2)} for r in live.values()),
                     key=lambda r: -float(r["elapsed_s"]))[:WAITING_KEEP]
    out = {"ts": now_iso(),
           "why": WHY_FOLLOW_UP if follows else WHY_FIRST,
           "trigger": {"method": row["method"], "path": row["path"],
                       "elapsed_s": round(now - row["started"], 2)},
           "slow_request_s": float(slow_request_s),
           "waiting": waiting,
           # BOTH pools plus the stream gate, from the reader `/api/debug/threads` serves:
           # the anyio limiter alone is the pool every `asyncio.to_thread` never touches.
           "report": api_debug.thread_report(state)}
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
