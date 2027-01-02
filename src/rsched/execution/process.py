"""The ONE process seam: `run_jailed` runs an already-jailed command for all three callable kinds
— a library util, a routine's own script and the `shell` action.

Each kind composes its own jail (`sandbox.wrap`); the process handling is here once, so none of
them can lose a protection the others have: the command leads its own process group, ends with
its deadline, its run's abort, a person's cancel or a disk it fills under its floor
(`core/diskfloor.py`), and its output comes back capped and with the secrets it was handed
redacted.
"""

from __future__ import annotations

import logging
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from rsched.core import diskfloor, procgroup
from rsched.redaction.captured_output import CapturedOutput, read_capped

log = logging.getLogger("rsched.execution.process")

#: What a call that ran out of clock exits with (`timeout(1)`'s convention). POSITIVE, like the
#: two below: a negative return code means "killed by signal N", which the engine files as a
#: kernel kill.
TIMEOUT_EXIT = 124
#: What a call its RUN'S ABORT ended exits with — the code an aborted run itself exits with.
ABORT_EXIT = 130
#: What a call A PERSON CANCELLED exits with. Its own code and never the deadline's: a run told
#: "timed out" sensibly retries, and retrying what a person just stopped is what a cancel forbids.
CANCEL_EXIT = 125
#: What a call THE DISK FLOOR ended exits with (`core/diskfloor.py`). Its own code for the reason
#: the cancel has one: a run told "timed out" tries again, and this command fills the disk again.
DISK_EXIT = 122
#: How often a waiting call asks whether its run was aborted or it was itself cancelled.
ABORT_POLL_S = 0.25
#: Cap on captured stdout/stderr per jailed call. Observations truncate far below it; the cap
#: only stops a runaway printer from ballooning engine memory.
OUTPUT_CAP = 1_000_000


@dataclass(frozen=True, slots=True)
class Jailed:
    """One jailed subprocess's outcome. Both streams are already bounded and say whether the
    capture itself lost anything (`CapturedOutput.capture_truncated`).
    """

    returncode: int
    stdout: CapturedOutput
    stderr: CapturedOutput
    timed_out: bool
    aborted: bool = False
    cancelled: bool = False
    disk_low: bool = False

    @property
    def exit_code(self) -> int:
        """What the callable reports: `CANCEL_EXIT`, `ABORT_EXIT`, `DISK_EXIT`, `TIMEOUT_EXIT`,
        else the command's own code. The order is the contract — one poll can see two endings
        at once, and the run must learn of the most deliberate one.
        """
        if self.cancelled:
            return CANCEL_EXIT
        if self.aborted:
            return ABORT_EXIT
        if self.disk_low:
            return DISK_EXIT
        if self.timed_out:
            return TIMEOUT_EXIT
        return self.returncode


def _config_bytes(routine_dir: Path | None) -> bytes | None:
    """`routine.yaml`'s content, or None when there is none (or it cannot be read)."""
    if routine_dir is None:
        return None
    try:
        return (routine_dir / "routine.yaml").read_bytes()
    except OSError:
        return None


def _config_changed(routine_dir: Path | None, before: bytes | None, label: str) -> str:
    """The note for a `routine.yaml` that moved across the call, "" when it did not.

    Detection, not prevention: where the jail cannot withhold the file this is the only
    mechanism, and the operator's own save is a legitimate concurrent writer — so the note names
    both possibilities and reverts nothing.
    """
    if routine_dir is None or _config_bytes(routine_dir) == before:
        return ""
    log.warning("routine.yaml changed while %s ran in %s — a run never writes its own config",
                label or "a jailed command", routine_dir)
    return (f"routine.yaml changed while {label or 'this command'} ran. Config is the user's "
            "and no run edits it — if this call wrote it, revert it and request the change "
            "with a deferred ask_user instead (if the operator just saved the routine page, "
            "this is that save)")


def run_jailed(cmd: list[str], *, env: dict[str, str], cwd: Path, timeout: int,
               label: str = "", cap: int = OUTPUT_CAP,
               config_seal: Path | None = None,
               aborted: Callable[[], bool] | None = None,
               cancelled: Callable[[], bool] | None = None,
               secrets: Mapping[str, str] | None = None) -> Jailed:
    """Run one command `sandbox.wrap` composed and bring back at most `cap` characters of each
    stream, whatever it printed before an early ending included.

    `aborted` (the run is stopping) and `cancelled` (a person stopped this call) are asked every
    `ABORT_POLL_S`; either ends the whole process group as the deadline does, because the
    group's own session keeps every signal aimed at the engine away from it. So does a disk the
    command fills under its floor, for a command of a run (`diskfloor.watch`). `secrets` are the
    credentials `env` carries, redacted from both streams; `label` names the callable in the
    notes; `config_seal` is a routine dir whose `routine.yaml` is compared across the call.
    """
    name = label or "the command"
    if aborted is not None and aborted():
        return Jailed(ABORT_EXIT, CapturedOutput(""),
                      CapturedOutput(f"{name} was not started: the run was aborted"), False,
                      aborted=True)
    before = _config_bytes(config_seal)
    disk = diskfloor.watch(cwd)
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as out_f, \
            tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as err_f:
        try:
            proc = subprocess.Popen(cmd, stdout=out_f, stderr=err_f,
                                    stdin=subprocess.DEVNULL, text=True, env=env,
                                    cwd=str(cwd), start_new_session=True)
        except OSError as exc:
            return Jailed(2, CapturedOutput(""),
                          CapturedOutput(f"could not run {name}: {exc}"), False)
        started = time.monotonic()
        try:
            stop = _wait(proc, timeout, aborted, cancelled, disk)
        except BaseException:
            procgroup.terminate(proc)
            raise
        notes = []
        if stop:
            ran = int(time.monotonic() - started)
            ended = ("terminated" if procgroup.terminate(proc)
                     else f"killed {procgroup.TERM_GRACE_S}s after SIGTERM")
            # The run reads this note, so each ending says which one it was in its own words.
            notes.append(
                f"{name} timed out after {timeout}s (process group {ended})"
                if stop == "timeout" else
                f"{name} was cancelled by the user after {ran}s (process group {ended}) — a "
                f"person stopped this call deliberately, so do not simply run it again: take "
                f"the cancel as the instruction it is"
                if stop == "cancel" else
                f"{name} was ended after {ran}s (process group {ended}): "
                f"{diskfloor.note(disk.found)}"
                if stop == "disk" and disk is not None and disk.found is not None else
                f"{name} was ended by the run's abort after {ran}s (process group {ended})")
        notes += [n for n in (_config_changed(config_seal, before, label),) if n]
        return Jailed(proc.returncode, read_capped(out_f, cap, secrets=secrets),
                      read_capped(err_f, cap, diagnostic="; ".join(notes), secrets=secrets),
                      stop == "timeout", aborted=stop == "abort",
                      cancelled=stop == "cancel", disk_low=stop == "disk")


def _wait(proc: subprocess.Popen[str], timeout: int,
          aborted: Callable[[], bool] | None,
          cancelled: Callable[[], bool] | None = None,
          disk: diskfloor.Watch | None = None) -> str:
    """Why the wait for `proc` ended: "" (it exited), "timeout", "abort", "cancel" or "disk".

    One loop for all four. A cancel outranks an abort, both outrank the disk floor and all
    three a deadline reached at the same look — the order `Jailed.exit_code` reports. `disk`
    sets its own pace (`diskfloor.LOOK_EVERY_S`), so a poll for the other two costs it nothing.
    """
    deadline = time.monotonic() + timeout
    polled = aborted is not None or cancelled is not None
    step = ABORT_POLL_S if polled else diskfloor.LOOK_EVERY_S if disk is not None else None
    while True:
        left = max(0.0, deadline - time.monotonic())
        try:
            proc.wait(timeout=left if step is None else min(left, step))
        except subprocess.TimeoutExpired:
            if cancelled is not None and cancelled():
                return "cancel"
            if aborted is not None and aborted():
                return "abort"
            if disk is not None and disk.low() is not None:
                return "disk"
            if time.monotonic() >= deadline:
                return "timeout"
        else:
            return ""
