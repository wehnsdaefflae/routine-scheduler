"""A test session's MEMORY ADMISSION: it waits for room, runs no more workers than fit, and is
ended over its cap when its own tree is what filled the cgroup or the cgroup is near the limit
the kernel enforces — so the kernel never chooses a live routine run as an OOM victim instead,
and a suite inside its charge is not ended over a threshold with gigabytes still free.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
import time
from pathlib import Path

MEMINFO = Path("/proc/meminfo")
CGROUP = Path("/sys/fs/cgroup")

#: MB each selection must find free before it starts: the WHOLE cgroup's measured hold while it ran
#: (`held_peak_bytes` in `.gate-evidence/memory-peaks.jsonl`: anon + swap, never page cache),
#: rounded up to the next 256 MB on the MB figure. `browser` is measured in ANOTHER cgroup, the
#: `uitest` container's, and read against that one (`READERS_FOR`). `fast` is `fast_need_mb` at the
#: four workers its prose names.
NEED_MB = {"fast": 3840, "browser": 2560, "serial": 2816}

#: The fast charge is DERIVED from the worker count: a bare controller plus this much per worker.
#: Calibrate on `held` figures of stages that RAN TO COMPLETION — one killed part-way understates
#: its footprint, and `memory.current` counts reclaimable cache and overstates it.
CONTROLLER_HOLD_MB = 930
PER_WORKER_HOLD_MB = 700

#: What each selection is called in the wait's message: "the fast suite" named on a two-file
#: `-n 0` call reads as a memory leak in the candidate.
SELECTION_PROSE = {
    "fast": "the fast suite at 4 xdist workers",
    "browser": "the browser suite",
    "serial": "this serial selection (no xdist workers)",
}

#: Which readings bound a selection. Everything in THIS container is bound by host and cgroup
#: alike; the browser stage runs inside `uitest`, whose `mem_limit` bounds it whatever the host's
#: reclaimable total, so reading the host would refuse a stage with room to spare.
READERS_FOR = {"browser": ("this container's cgroup",)}

#: MB a session may hold above its charge before the watchdog ends it: the charge already carries
#: the rounding, this is the allowance for the tree genuinely growing since it was measured.
SLACK_MB = 512

#: MB that must stay free below the cgroup's own `memory.max` for a session inside its charge to
#: keep running. The cap is charged to the SESSION and the watchdog reads the WHOLE cgroup, so a
#: resident co-tenant — the daemon holds about 1.5 GB of this box's 5 GB — carries a healthy suite
#: over a cap its own tree never approached. Ending it there protects nothing: the kernel chooses
#: an OOM victim near the limit, not near the charge. This is the distance from the limit at which
#: that protection becomes real again, and it is only ever read as `limit - RESERVE_MB`.
RESERVE_MB = 1024

#: How often the watchdog samples — fast enough to see a worker's spike, too cheap to show up.
INTERVAL_S = 0.25


def fast_need_mb(workers: int) -> int:
    """A fast selection's charge at `workers` xdist workers, rounded UP to 256 MB — never below
    the `serial` charge it contains."""
    raw = CONTROLLER_HOLD_MB + max(0, int(workers)) * PER_WORKER_HOLD_MB
    return max(-(-raw // 256) * 256, NEED_MB["serial"])


def need_mb(selection: str, workers: int = 0) -> int:
    """The charge for one selection — one reading, so the wait and its message cannot disagree."""
    if selection == "fast" and workers:
        return fast_need_mb(workers)
    return NEED_MB[selection]


def prose_for(selection: str, workers: int = 0) -> str:
    """How the wait NAMES what it waits for, with the worker count it settled on."""
    if selection == "fast" and workers:
        return f"the fast suite at {workers} xdist workers"
    return SELECTION_PROSE.get(selection, f"the {selection} suite")


def selection_for(config, markexpr: str) -> str:
    """Which charge this session pays — by what it will really start."""
    if "not ui" not in markexpr:
        return "browser"
    serial = (getattr(config.option, "dist", "no") == "no"
              or getattr(config.option, "numprocesses", None) in (0, None))
    return "serial" if serial else "fast"


def available_mb(meminfo: Path = MEMINFO) -> int | None:
    """The host's MemAvailable in MB, or None where it cannot be read."""
    try:
        for line in meminfo.read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _held_bytes(cgroup: Path) -> int | None:
    """Anon plus swapped bytes this cgroup holds — what an OOM is decided on, never the page
    cache `memory.current` also counts. None without a `memory.stat` to read."""
    try:
        stat = (cgroup / "memory.stat").read_text(encoding="ascii")
    except OSError:
        return None
    anon = next((int(line.split()[1]) for line in stat.splitlines()
                 if line.startswith("anon ")), None)
    if anon is None:
        return None
    try:
        swap = int((cgroup / "memory.swap.current").read_text(encoding="ascii"))
    except (OSError, ValueError):
        swap = 0
    return anon + swap


def cgroup_headroom_mb(cgroup: Path = CGROUP) -> int | None:
    """MB this cgroup can still HOLD before its `memory.max`, or None where there is no ceiling
    to read (the host itself, cgroup v1, `max`)."""
    try:
        limit = (cgroup / "memory.max").read_text(encoding="ascii").strip()
    except OSError:
        return None
    held = _held_bytes(cgroup)
    if not limit.isdigit() or held is None:
        return None
    return (int(limit) - held) // (1024 * 1024)


def cgroup_limit_mb(cgroup: Path = CGROUP) -> int | None:
    """This cgroup's `memory.max` in MB — what the kernel actually enforces, against which a
    session's charge is a policy threshold far below. None where there is no ceiling to read."""
    try:
        limit = (cgroup / "memory.max").read_text(encoding="ascii").strip()
    except OSError:
        return None
    return int(limit) // (1024 * 1024) if limit.isdigit() else None


def cgroup_hold_mb(_pid: int = 0, cgroup: Path = CGROUP) -> float:
    """What this cgroup holds right now in MB — the watchdog's reading; 0.0 where there is no
    cgroup, which is below every cap, so an unreadable box never ends a session."""
    return (_held_bytes(cgroup) or 0) / 1048576.0


def session_hold_mb(pid: int | None = None, proc: Path = Path("/proc")) -> float | None:
    """What THIS session's own process tree holds in MB — the controller plus its descendants,
    RSS from each `statm`. None where /proc cannot be walked, so the message simply omits the
    split rather than guessing one. The cgroup's own reading is the authority for the CAP; this
    is only how the kill tells a suite that outgrew its charge from a co-tenant that did not."""
    try:
        parent: dict[int, int] = {}
        rss: dict[int, int] = {}
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                stat = (entry / "stat").read_text(encoding="ascii", errors="replace")
                pages = (entry / "statm").read_text(encoding="ascii").split()[1]
            except (OSError, IndexError):
                continue
            here = int(entry.name)
            parent[here] = int(stat[stat.rfind(")") + 2:].split()[1])
            rss[here] = int(pages) * os.sysconf("SC_PAGE_SIZE")
    except OSError:
        return None
    root, tree, frontier = int(pid if pid is not None else os.getpid()), set(), None
    while frontier != tree:
        frontier = set(tree)
        tree = {root} | {p for p, pp in parent.items() if p == root or pp in frontier | {root}}
    return sum(rss.get(p, 0) for p in tree) / 1048576.0


def headroom_mb(*, read=None, read_cgroup=None) -> int | None:
    """The MB a selection may use: the SMALLER of host MemAvailable and the cgroup's headroom —
    the pair the wait enforces, so the worker count and the wait cannot disagree."""
    readers = (read or available_mb, read_cgroup or globals()["cgroup_headroom_mb"])
    have = [mb for mb in (reader() for reader in readers) if mb is not None]
    return min(have) if have else None


def readings_for(selection: str, read, read_cgroup) -> tuple[tuple[str, int | None], ...]:
    """The (name, MB) readings that may hold `selection` back, in the order the wait names them."""
    every = (("host memory", read), ("this container's cgroup", read_cgroup))
    allowed = READERS_FOR.get(selection)
    return tuple((name, reader()) for name, reader in every
                 if allowed is None or name in allowed)


def should_wait(config) -> bool:
    """Is this the CONTROLLER of a real session — the one process that may block? A worker
    carries `workerinput`; a unit test's config stub has no `pluginmanager`, and one that waited
    would hold the shared gate lock until the test timeout."""
    return not hasattr(config, "workerinput") and hasattr(config, "pluginmanager")


def wait_for_config(config, markexpr: str) -> None:
    """Wait for what THIS session will really start, then watch it: the cap is the charge, or
    what the deadline admitted when that is larger, plus `SLACK_MB` — never the memory that
    happens to be free, which would end a healthy stage on a busy box."""
    selection = selection_for(config, markexpr)
    workers = getattr(config.option, "numprocesses", 0) or 0
    admitted = wait_for_memory(selection, workers)
    if admitted is not None:
        Watchdog(cap=max(admitted, need_mb(selection, workers)) + SLACK_MB,
                 ceiling=cgroup_limit_mb()).start()


def wait_for_memory(selection: str, workers: int = 0, *, read=available_mb,
                    read_cgroup=cgroup_headroom_mb, read_hold=None, sleep=time.sleep,
                    clock=time.monotonic) -> int | None:
    """Block until `selection` fits, then say what it was admitted at in MB of CGROUP HOLD: its
    charge, or — past the deadline — what was free PLUS what the cgroup already holds (the unit
    the watchdog reads; the free MB alone would sit below the daemon's own hold and end the
    session at collection). None when the wait is switched off."""
    if os.environ.get("RSCHED_TEST_MEM_WAIT", "") == "0":
        return None
    need, what = need_mb(selection, workers), prose_for(selection, workers)
    deadline = clock() + float(os.environ.get("RSCHED_TEST_MEM_WAIT_S") or 1200)
    told = False
    while True:
        short = [(name, have) for name, have in readings_for(selection, read, read_cgroup)
                 if have is not None and have < need]
        if not short:
            return need
        name, have = min(short, key=lambda s: s[1])
        if clock() >= deadline:
            bound = int(have) + int((read_hold or cgroup_hold_mb)())
            sys.stderr.write(f"memgate: {name} still has only {have} MB and {what} wants "
                             f"{need} MB — STARTING IT ANYWAY, bounded at {bound} MB of cgroup "
                             "hold by the watchdog (tests/support/memgate.py), because refusing "
                             "guarantees no verdict while a bounded run can still produce "
                             "one.\n")
            return bound
        if not told:
            sys.stderr.write(f"memgate: {name} has {have} MB, {what} needs {need} "
                             "MB — waiting for it to free memory\n")
            told = True
        sleep(15)


class Watchdog:
    """A daemon thread that samples the cgroup's hold and ENDS THE SESSION over its cap — once the
    hold is the session's own or the cgroup is within `RESERVE_MB` of its enforced limit."""

    def __init__(self, *, cap: int, pid: int | None = None, ceiling: int | None = None,
                 read=cgroup_hold_mb, kill=os.kill, sleep=time.sleep, warn=None,
                 read_session=None) -> None:
        self.cap = int(cap)
        self.ceiling = int(ceiling) if ceiling else None
        self.pid = int(pid if pid is not None else os.getpid())
        self._read, self._kill, self._sleep = read, kill, sleep
        self._read_session = read_session or session_hold_mb
        self._warn = warn or sys.stderr.write
        self.killed_at_mb: float | None = None

    def sample(self) -> float:
        """Take ONE reading and SIGINT the session the first time it is over the cap AND that
        reading is the session's own doing or the cgroup is near its real limit — SIGINT so pytest
        stops its workers and still reports; once, so an overrun is not a signal storm."""
        held = float(self._read(self.pid))
        if held > self.cap and self.killed_at_mb is None and self._is_pressure(held):
            self.killed_at_mb = held
            self._warn(f"memgate: this CGROUP holds {held:.0f} MB, over this session's "
                       f"{self.cap} MB cap{self._of_limit()} — ENDING IT so the kernel does not "
                       f"choose an OOM victim instead "
                       f"(tests/support/memgate.py).{self._blame(held)}\n")
            self._kill(self.pid, signal.SIGINT)
        return held

    def _of_limit(self) -> str:
        """The cgroup's real limit beside the charge, so a reader can tell a policy threshold from
        memory pressure without going to the cgroup counters."""
        return f" (of this cgroup's {self.ceiling} MB limit)" if self.ceiling else ""

    def _is_pressure(self, held: float) -> bool:
        """Is ending the session the thing that protects a live routine run? It is when the
        session's own tree is past the charge, when that share cannot be read, or when the cgroup
        has come within `RESERVE_MB` of the limit the kernel enforces. A session inside its charge
        while the cgroup has room is over a threshold, not out of memory, and killing it costs a
        release gate without saving anyone a byte."""
        if self.ceiling is None:
            return True
        mine = self._read_session(self.pid)
        return mine is None or mine > self.cap or held > self.ceiling - RESERVE_MB

    def _blame(self, held: float) -> str:
        """Say WHOSE memory this was: the cap is charged to the session, but the reading is the
        whole cgroup's, so a co-tenant can end a suite that is inside its own charge — and the
        two call for opposite actions."""
        mine = self._read_session(self.pid)
        if mine is None:
            return (" Retry with a narrower selection or on a quieter box — and check what else"
                    " shares this cgroup before concluding the suite outgrew its charge.")
        if mine <= self.cap:
            return (f" Its own process tree holds only {mine:.0f} MB, INSIDE that cap: the rest"
                    f" is other processes in the same cgroup. Find the co-tenant — retrying a"
                    f" narrower selection will not help a session that is already within"
                    f" budget.")
        return (f" Its own process tree holds {mine:.0f} MB, over the cap by itself, so this is"
                f" the suite's own footprint: retry with a narrower selection, or re-measure"
                f" PER_WORKER_HOLD_MB against a stage that ran to completion.")

    def start(self) -> Watchdog:
        """Sample in a DAEMON thread, so a session that ends first is never held open by it."""
        threading.Thread(target=self._loop, name="memgate-watchdog", daemon=True).start()
        return self

    def _loop(self) -> None:
        while True:
            self.sample()
            self._sleep(INTERVAL_S)
