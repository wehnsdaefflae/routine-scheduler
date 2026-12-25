"""The memory high-water mark of the `uitest` container's OWN cgroup, for one job.

Read here because the caller sits in another container and cannot. It can say "this stage peaked at
N of its M ceiling" and NEVER "no OOM occurred": a restart starts a fresh cgroup, so only the
host's `journalctl -k` settles that. Best effort throughout: what cannot be read is absent, never
zero, and changes no job's outcome.
"""
# Which number it is, as the reading's `bound` says:
#   exact  `memory.peak`, reset for this job, which had the container to itself.
#   lower  `memory.current` sampled while the job ran, because that reset did not happen — as in the
#          compose service, whose /sys/fs/cgroup is read-only. A spike between samples is missed.
#          The unreset mark rides along as `cgroup_lifetime_peak_bytes`: the container's whole life,
#          so a bound from above.
#   upper  the mark alone, when it covers more than this job and there was nothing to sample.
from __future__ import annotations

import threading
from pathlib import Path

#: Where the cgroup v2 unified hierarchy is mounted, and the file naming this process's place
#: in it. Both are arguments everywhere below, so a test can point them at a tree it built.
CGROUP_ROOT = Path("/sys/fs/cgroup")
PROC_CGROUP = Path("/proc/self/cgroup")
#: Seconds between `memory.current` samples, taken only where the kernel's mark was not reset.
SAMPLE_EVERY_S = 0.5


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None


def _read_int(path: Path) -> int | None:
    """The integer in a cgroup file, or None — which `max` reads as too: no ceiling is no number."""
    try:
        return int(_read_text(path) or "")
    except ValueError:
        return None


def _write_zero(path: Path) -> bool:
    """Reset a kernel high-water mark, where the kernel allows it (memory.peak: Linux 6.1+)."""
    try:
        path.write_text("0", encoding="utf-8")
        return True
    except OSError:
        return False


def _candidates(root: Path, proc: Path) -> list[Path]:
    relative = ""
    for line in (_read_text(proc) or "").splitlines():
        if line.startswith("0::"):                      # the v2 unified hierarchy's own line
            relative = line[3:].strip().lstrip("/")
    return [root / relative, root] if relative else [root]


def cgroup_dir(root: Path | None = None, proc: Path | None = None) -> Path | None:
    """This process's own cgroup v2 directory as the kernel exposes it, or None.

    In a cgroup namespace of its own — a container's default — `/proc/self/cgroup` reads `0::/` and
    the files sit at the mount root; without one it names a sub-path of the mount. Both are tried,
    most specific first. The defaults are read here rather than bound as arguments, so a test can
    rebind them.
    """
    root = CGROUP_ROOT if root is None else root
    proc = PROC_CGROUP if proc is None else proc
    for candidate in _candidates(root, proc):
        if (candidate / "memory.peak").exists() or (candidate / "memory.current").exists():
            return candidate
    return None


def _reading(where: Path, peak: int, bound: str, samples: int, overlapped: bool,
             lifetime: int | None = None) -> dict:
    limit = _read_int(where / "memory.max")
    reading = {"peak_bytes": peak,
               "limit_bytes": limit,
               "peak_pct_of_limit": round(100.0 * peak / limit, 1) if limit else None,
               "bound": bound,
               "samples": samples,
               "cgroup": str(where),
               "jobs_overlapped": overlapped,
               # Never true, whatever the number is.
               "proves_no_oom": False}
    # Beside a sampled number, never instead of it: it covers every job this container ever ran.
    if lifetime is not None:
        reading["cgroup_lifetime_peak_bytes"] = lifetime
        if limit:
            reading["lifetime_pct_of_limit"] = round(100.0 * lifetime / limit, 1)
    return reading


class Watch:
    """One job's memory reading: opened when the job starts, read back when it exits.

    `exclusive` says this job has the container's cgroup to itself, which is what makes resetting
    `memory.peak` meaningful. The runner sets `overlapped` on every live Watch when it starts a
    second job, whose memory is in the same cgroup.
    """

    def __init__(self, where: Path | None, exclusive: bool = True) -> None:
        self.where = where
        self.overlapped = not exclusive
        self._reset = False
        self._samples = 0
        self._sampled: int | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if where is None:
            return
        if (where / "memory.peak").exists():
            self._reset = exclusive and _write_zero(where / "memory.peak")
        # Sample unless the reset actually happened: only a reset mark covers this job alone.
        if not self._reset and (where / "memory.current").exists():
            self._thread = threading.Thread(target=self._sample, name="uitest-memory",
                                            daemon=True)
            self._thread.start()

    def _sample(self) -> None:
        """Poll `memory.current` until the job ends. A daemon thread that only ever reads."""
        while True:
            value = _read_int(self.where / "memory.current") if self.where else None
            if value is not None:
                self._samples += 1
                self._sampled = value if self._sampled is None else max(self._sampled, value)
            if self._stop.wait(SAMPLE_EVERY_S):
                return

    def finish(self) -> dict | None:
        """The job's reading, or None when nothing could be measured. NEVER raises: a failed
        measurement must not change the outcome of the job it was only watching.
        """
        try:
            return self._read_back()
        except Exception:        # EVERY failure, deliberately: see this method's docstring
            return None

    def _read_back(self) -> dict | None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=SAMPLE_EVERY_S * 4)
        if self.where is None:
            return None
        lifetime = _read_int(self.where / "memory.peak")
        if self._sampled is not None:     # sampled: no resettable memory.peak for this job
            return _reading(self.where, self._sampled, "lower", self._samples,
                            self.overlapped, lifetime)
        if lifetime is None:
            return None
        exact = self._reset and not self.overlapped
        return _reading(self.where, lifetime, "exact" if exact else "upper", 0, self.overlapped)


def watch(exclusive: bool = True, root: Path | None = None,
          proc: Path | None = None) -> Watch:
    """Start watching this container's own cgroup for the job about to run. Never raises."""
    try:
        return Watch(cgroup_dir(root, proc), exclusive)
    except Exception:            # a job must never fail because its watch could not be opened
        return Watch(None, exclusive)
