"""The machine's states and who needs it: started for the first lease, suspended some minutes after
the last, ended cleanly or lost.

One lock guards the leases and the state together, so "nobody needs it" and "begin to suspend" are
one step, and a lease that arrives a moment later waits for the suspend and resumes the machine.
Only one transition runs at a time (`_moving`), outside the lock.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from .config import Settings
from .guest import PROTOCOL, Guest, GuestLostError, GuestRefusedError
from .hypervisor import HypervisorError
from .leases import Lease
from .snapshot import Marker, Snapshot
from .wire import RefusalError

log = logging.getLogger("machine.broker")

STATES = ("off", "starting", "running", "suspending", "suspended", "failed")
BOOT_TIMEOUT_S = 120
#: How long a start waits for the host to have the memory, and what must stay free beyond it.
MEMORY_WAIT_S = 120
MEMORY_RESERVE_MB = 512
#: Losses in a row, without a suspend between, after which only the operator starts it again.
MAX_LOSSES = 2


class Engine(Protocol):
    """What the machine asks of its hypervisor."""

    def alive(self) -> bool: ...
    def boot(self, memory_mb: int) -> None: ...
    def restore(self, snapshot: Path) -> None: ...
    def save(self, snapshot: Path) -> None: ...
    def power_off(self) -> None: ...
    def kill(self) -> None: ...
    def log_tail(self) -> str: ...


class Tenants(Protocol):
    """What the machine asks of the users' sessions before it goes."""

    def log_off_all(self) -> None:
        """Log everybody off in the guest. Never raises: what fails taints the machine."""

    def abandon(self) -> None:
        """Forget every session and end what served it on the host; the guest is gone."""


class _Attempt:
    """One start and how it ended, for everybody who waited for it."""

    error: RefusalError | None = None


class Machine:
    """The state, the leases, and the one transition in progress."""

    def __init__(self, engine: Engine, guest: Guest, snapshot: Snapshot,
                 settings: Callable[[], Settings], *, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep,
                 free_mb: Callable[[], int] | None = None,
                 ceiling_mb: Callable[[], int | None] | None = None) -> None:
        self.engine = engine
        self.guest = guest
        self.snapshot = snapshot
        self.settings = settings
        self.tenants: Tenants | None = None
        self._clock = clock
        self._sleep = sleep
        self._free_mb = free_mb or available_mb
        # Only the broker of the machine container may read its own cgroup as the machine's
        # ceiling. A Machine stood up anywhere else — the test world, the engine's own
        # process — is in a cgroup that says nothing about the machine, and a ceiling read
        # there refuses starts that the real container would allow.
        self._ceiling_mb = ceiling_mb or (lambda: None)
        self._changed = threading.Condition()
        self._moving = False
        self._attempt: _Attempt | None = None
        self._closing = False
        self._losses = 0
        self._tainted = ""
        self.leases: dict[str, Lease] = {}
        self.epoch = 0
        saved = snapshot.marker()
        self.state = "suspended" if saved else "off"
        self.since = saved.saved_at if saved else clock()
        self.booted_at: float | None = None
        self.memory_mb = 0
        self.idle_since: float | None = None
        self.last_suspend: dict | None = None
        self.last_error = ""

    # -- leases ------------------------------------------------------------------------------

    def acquire(self, lease: Lease, waiting: Callable[[str], None]) -> None:
        """Return with the machine running for `lease`, started when it was not. The lease counts
        from the first moment, so no suspend begins while it waits.
        """
        with self._changed:
            if self._closing:
                raise RefusalError("unavailable", "the machine's container is stopping")
            self.leases[lease.id] = lease
        try:
            self._await_running(lease, waiting)
        except BaseException:
            self.release(lease)
            raise

    def _await_running(self, lease: Lease, waiting: Callable[[str], None]) -> None:
        told = ""
        while True:
            attempt = None
            with self._changed:
                lease.refuse_if_over()
                if self._closing:
                    raise RefusalError("unavailable", "the machine's container is stopping")
                if not self._moving:
                    if self.state == "failed":
                        raise RefusalError("failed", f"the machine failed {MAX_LOSSES} times and "
                                           "stays off until the operator powers it off: "
                                           f"{self.last_error}")
                    if self.state == "running" and not self._due_for_clean_boot():
                        lease.epoch, lease.waiting = self.epoch, False
                        self.idle_since = None
                        return
                    attempt = self._attempt = _Attempt()
                    self._move("starting")
                else:
                    ongoing, state = self._attempt, self.state
            if attempt is not None:
                with contextlib.suppress(OSError):      # a caller that left does not stop the start
                    waiting("the machine is starting")
                self._start(attempt)
                if attempt.error:
                    raise attempt.error
                continue
            if state != told:
                told = state
                waiting(f"the machine is {state}")
            with self._changed:
                self._changed.wait_for(lambda: not self._moving or lease.over.is_set(), 1)
                if not self._moving and ongoing is not None and ongoing.error:
                    raise ongoing.error

    def release(self, lease: Lease) -> None:
        """The lease is over and everything it had is cleaned up."""
        with self._changed:
            if self.leases.pop(lease.id, None) and not self.leases:
                self.idle_since = self._clock()

    def _due_for_clean_boot(self) -> bool:
        """Whether the running system must go before anybody uses it again; never while somebody
        does. Caller holds the lock.
        """
        if any(not lease.waiting for lease in self.leases.values()):
            return False
        return bool(self._tainted) or (
            self._clock() - (self.booted_at or 0) >= self.settings().fresh_boot_h * 3600)

    # -- transitions -------------------------------------------------------------------------

    def _move(self, state: str) -> None:
        """Begin a transition. Caller holds the lock."""
        self._moving = True
        self.state, self.since = state, self._clock()

    def _arrive(self, state: str) -> None:
        with self._changed:
            self._moving = False
            self._attempt = None
            self.state, self.since = state, self._clock()
            log.info("the machine is %s", state)
            self._changed.notify_all()

    def _start(self, attempt: _Attempt) -> None:
        """Resume or boot. How it ended is in `attempt`; never raises."""
        rest = "suspended" if self.snapshot.marker() else "off"
        try:
            settings = self.settings()
            if self.engine.alive():
                self._shut_down()
                rest = "off"
            self._wait_for_memory(settings.memory_mb)
        except RefusalError as exc:
            attempt.error = exc
            self.last_error = exc.message
            self._arrive(rest)
            return
        except Exception as exc:
            self._lose(f"the machine could not be started: {type(exc).__name__}: {exc}", attempt)
            return
        try:
            if not self._resume(settings):
                self._boot(settings)
        except Exception as exc:
            tail = self.engine.log_tail()
            self._lose(f"the machine did not start: {exc}" + (f"\n{tail}" if tail else ""),
                       attempt)
            return
        self.memory_mb = settings.memory_mb
        self._tainted = ""
        with self._changed:
            self.epoch += 1
        self._arrive("running")

    def _resume(self, settings: Settings) -> bool:
        """Restore the snapshot; False, with it deleted, when the machine must boot clean."""
        why = self.snapshot.unusable(settings, self._clock())
        if why:
            log.info("booting clean: %s", why)
            self.snapshot.discard()
            return False
        marker = self.snapshot.claim()
        try:
            self.engine.restore(self.snapshot.path)
            self._greet()
        except (HypervisorError, GuestLostError, GuestRefusedError, OSError) as exc:
            self.last_error = (f"the snapshot could not be restored, so it booted clean: {exc}\n"
                               f"{self.engine.log_tail()}").strip()
            log.warning("%s", self.last_error)
            self.engine.kill()
            self.snapshot.discard()
            return False
        self.snapshot.discard()
        self.booted_at = marker.booted_at if marker else self._clock()
        return True

    def _boot(self, settings: Settings) -> None:
        self.engine.boot(settings.memory_mb)
        self._greet()
        self.booted_at = self._clock()

    def _greet(self) -> None:
        """Wait for the supervisor, then set its clock: a restored guest is behind by the time it
        was suspended, and has nothing that would notice.
        """
        deadline = self._clock() + BOOT_TIMEOUT_S
        refused = ""
        while self._clock() < deadline:
            if not self.engine.alive():
                raise GuestLostError("the hypervisor ended while the guest started")
            try:
                hello = self.guest.ask("hello")
            except GuestLostError:
                self._sleep(0.5)
                continue
            except GuestRefusedError as exc:
                # The supervisor refuses `hello` WITH A REASON while it cannot log users in, and
                # one of those reasons is permanent: a guest built on a kernel whose Landlock is
                # too old. Retrying is right for the transient one and the wait is the same, but
                # throwing the words away leaves "did not answer within 120 s" — a timeout where
                # there was a diagnosis. The last one said is carried to the end.
                refused = str(exc)
                self._sleep(0.5)
                continue
            if hello.get("protocol") != PROTOCOL:
                raise GuestLostError(f"the guest speaks protocol {hello.get('protocol')}, not "
                                     f"{PROTOCOL}")
            self.guest.ask("set_clock", time=self._clock())
            return
        raise GuestLostError(f"the guest's supervisor did not answer within {BOOT_TIMEOUT_S} s"
                             + (f"; it last refused: {refused}" if refused else ""))

    def _wait_for_memory(self, memory_mb: int) -> None:
        need = memory_mb + MEMORY_RESERVE_MB
        # The HOST's free memory is not the binding constraint: this container has a ceiling of
        # its own, and a machine asked for more than that passes the host check, starts, and is
        # killed by the container's cgroup mid-run — which the broker can only read afterwards
        # as "the hypervisor ended by itself". Refuse it up front, naming the setting to change.
        if (ceiling := self._ceiling_mb()) is not None and need > ceiling:
            raise RefusalError(
                "unavailable",
                f"the machine is set to {memory_mb} MB and needs {need} MB with its overhead, "
                f"but this container may use {ceiling} MB in all: raise "
                f"RSCHED_MACHINE_MEM_LIMIT in .env (and recreate the container), or lower the "
                f"machine's memory in Settings")
        for _ in range(MEMORY_WAIT_S):
            if self._free_mb() >= need:
                return
            self._sleep(1)
        raise RefusalError("unavailable", f"the host has {self._free_mb()} MB of memory free and "
                           f"the machine needs {need}; it was waited for {MEMORY_WAIT_S} s")

    def _shut_down(self) -> None:
        """End the running system cleanly, everybody logged off first."""
        if self.tenants is not None:
            self.tenants.log_off_all()
        self.engine.power_off()
        if self.tenants is not None:
            self.tenants.abandon()
        self.snapshot.discard()

    def _lose(self, why: str, attempt: _Attempt | None = None) -> None:
        """The machine is gone without a shutdown: count it, tell everybody, clean up the host.
        Runs inside a transition and ends it.
        """
        log.error("%s", why)
        self.last_error = why
        self._losses += 1
        if attempt is not None:
            attempt.error = RefusalError("unavailable", why)
        else:
            self._end_leases("lost", f"the machine was lost: {why}")
        self.engine.kill()
        if self.tenants is not None:
            self.tenants.abandon()
        self._arrive("failed" if self._losses >= MAX_LOSSES else "off")

    def _end_leases(self, why: str, message: str) -> None:
        with self._changed:
            leases = list(self.leases.values())
        for lease in leases:
            lease.end(why, message)

    def lost(self, epoch: int, why: str) -> None:
        """The guest of running period `epoch` cannot be reached any more. Cleaned up on a thread of
        its own: the caller holds a user whose session the cleaning needs.
        """
        with self._changed:
            if self._moving or self.state != "running" or epoch != self.epoch:
                return
            self._move("off")
        threading.Thread(target=self._lose, args=(why,), daemon=True).start()

    def taint(self, why: str) -> None:
        """Something could not be taken out of the guest. It keeps running for the others, is never
        saved, and boots clean at its next use.
        """
        log.error("the machine will not be suspended: %s", why)
        self._tainted = self.last_error = why

    def tick(self) -> None:
        """Notice a machine that died, and suspend one that nobody needed for long enough. Called
        every few seconds.
        """
        with self._changed:
            if self._moving or self.state != "running":
                return
            dead = not self.engine.alive()
            if dead:
                self._move("off")
            elif self.leases or not self._idle_long_enough():
                return
            else:
                self._move("suspending")
        if dead:
            self._lose("the hypervisor ended by itself\n" + self.engine.log_tail())
        else:
            self._suspend()

    def _idle_long_enough(self) -> bool:
        if self._tainted:
            return True
        try:
            limit = self.settings().idle_suspend_min * 60
        except RefusalError:
            limit = 0           # nobody can use it until the settings are repaired
        return self._clock() - (self.idle_since or self.since) >= limit

    def _suspend(self) -> None:
        """Save the machine to disk and end it, or shut it down when it cannot be saved."""
        began = self._clock()
        try:
            if self.tenants is not None:
                self.tenants.log_off_all()
            if self._tainted:
                self._shut_down()
                self._arrive("off")
                return
            self.snapshot.prepare()
            self.engine.save(self.snapshot.path)
            now = self._clock()
            self.snapshot.seal(Marker(self.snapshot.image_id(), self.memory_mb,
                                      self.snapshot.env.cpus, self.booted_at or began, now))
        except Exception as exc:
            self.last_error = f"the machine could not be suspended and was ended: {exc}"
            log.exception("suspend")
            self.engine.kill()
            self.snapshot.discard()
            if self.tenants is not None:
                self.tenants.abandon()
            self._arrive("off")
            return
        self._losses = 0
        self.last_suspend = {"at": now, "seconds": round(now - began, 1)}
        self._arrive("suspended")

    # -- the operator and the container ------------------------------------------------------

    def power_off(self) -> None:
        """End every lease and shut the machine down. Also the way out of `failed`."""
        with self._changed:
            self._changed.wait_for(lambda: not self._moving)
            self._move(self.state)
        self._end_leases("power_off", "the operator powered the machine off")
        try:
            self._shut_down()
        finally:
            self._losses = 0
            self._tainted = ""
            self._arrive("off")

    def close(self) -> None:
        """The container stops: suspend when nobody needs the machine, else shut it down cleanly.
        No lease is given afterwards.
        """
        with self._changed:
            self._closing = True
            self._changed.notify_all()
            self._changed.wait_for(lambda: not self._moving)
            if self.state != "running":
                return
            needed = bool(self.leases)
            self._move("running" if needed else "suspending")
        if not needed:
            self._suspend()
            return
        self._end_leases("stopping", "the machine's container is stopping")
        try:
            self._shut_down()
        finally:
            self._arrive("off")

    def describe(self) -> dict:
        """The machine's part of the operator's view."""
        with self._changed:
            up = self.state == "running"
            return {"state": self.state, "since": self.since,
                    "booted_at": self.booted_at if up else None,
                    "idle_since": self.idle_since if up else None,
                    "memory_mb": self.memory_mb if up else 0,
                    "needed_by": [lease.describe() for lease in self.leases.values()],
                    "last_suspend": self.last_suspend, "last_error": self.last_error}


def container_ceiling_mb() -> int | None:
    """What THIS container may use in all, or None where nothing says.

    The host's free memory is the figure `/proc/meminfo` shows a container, and it is not the
    one that kills: the container's own cgroup is. `max` means no ceiling of its own, and a
    cgroup v1 host or a plain process has no such file at all — in both cases there is nothing
    to refuse against, so the host check stands alone.
    """
    try:
        said = Path("/sys/fs/cgroup/memory.max").read_text(encoding="ascii").strip()
    except OSError:
        return None
    return None if said == "max" else int(said) // (1024 * 1024)


def available_mb() -> int:
    """What the host can give without swapping; the container sees the host's own figure."""
    for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    raise OSError("/proc/meminfo names no MemAvailable")
