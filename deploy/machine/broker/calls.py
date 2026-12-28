"""One command: its frames are carried from the guest to the caller until its exit, and nothing
pretends to know how one ended whose exit never came.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from .blocked import Blocked
from .guest import Guest, GuestLostError, GuestRefusedError
from .leases import HUNG_UP, MACHINE_GOES, Lease
from .wire import RefusalError, Wire

#: Between a caller's TERM and the KILL that follows it.
TERM_GRACE_S = 30
#: How long the guest gets to confirm that a killed command is gone.
KILL_CONFIRM_S = 10
_FRAMES = ({"started"}, {"stdout"}, {"stderr"}, {"exit"})


class Call:
    """A command in the guest, from the request to its exit."""

    def __init__(self, guest: Guest, caller: Wire, lease: Lease, blocked: Blocked) -> None:
        self._guest = guest
        self._blocked = blocked
        self._caller = caller
        self._lease = lease
        self._far: Wire | None = None
        self._timers: list[threading.Timer] = []
        self._asked_to_stop = False
        self._lock = threading.Lock()

    def run(self, uid: int, command: dict) -> None:
        """Run `command` as `uid` and relay it. RefusalError when it did not run, and with unknown
        effects when its end is not known. GuestLostError never leaves here: `lost` says it.
        """
        begun = self._blocked.mark()
        try:
            far = self._guest.open("run", uid=uid, **command)
        except GuestLostError as exc:
            raise RefusalError("lost", str(exc), self._effects_after(exc)) from None
        far.sock.settimeout(None)
        with self._lock:
            self._far = far
        try:
            self._lease.when_over(self._kill)
            self._relay(far, begun)
        finally:
            for timer in self._timers:
                timer.cancel()
            far.close()

    @staticmethod
    def _effects_after(exc: GuestLostError) -> str:
        """A request that broke off while it was sent may have arrived whole."""
        return "unknown" if exc.sent else "none"

    def _relay(self, far: Wire, begun: int) -> None:
        listening, started = True, False
        while True:
            try:
                frame = self._guest.answer(far, "run")
            except GuestRefusedError as exc:
                if started:
                    raise RefusalError("lost", f"the machine gave the command up: {exc}. What it "
                                               "did is unknown; do not simply run it again",
                                       "unknown") from None
                raise RefusalError("refused", f"the command was not run: {exc}") from None
            except GuestLostError as exc:
                raise self._ended_unseen(str(exc)) from None
            if set(frame) not in _FRAMES:
                raise RefusalError("lost", "the guest sent something that is no frame", "unknown")
            started = started or "started" in frame
            if self._lease.why in MACHINE_GOES and (frame.get("exit") or {}).get("signal"):
                raise self._ended_unseen("it was ended")    # not by anything the command did
            blocked = (self._blocked.since(begun, str(self._lease.user))
                       if listening and "exit" in frame else [])
            if listening:
                try:
                    if blocked:
                        self._caller.send({"blocked": blocked})
                    self._caller.send(frame)
                except OSError:
                    listening = False       # still followed to its exit: only that says it is gone
                    self._lease.end(HUNG_UP)
            if "exit" in frame:
                return

    def _ended_unseen(self, why: str) -> RefusalError:
        said = self._lease.message or f"the machine was lost: {why}"
        return RefusalError("lost", f"{said}. The command had been given to the machine, so what "
                                    "it did is unknown; do not simply run it again", "unknown")

    def term(self) -> None:
        """The caller asks the command to stop: TERM now, KILL after the grace. One that has not
        begun does not begin.
        """
        with self._lock:
            begun, again = self._far is not None, self._asked_to_stop
            self._asked_to_stop = True
        if not begun:
            self._lease.end("stopped", "the command was stopped before it began")
        elif not again and self._signal("TERM"):
            self._after(TERM_GRACE_S, self._kill)

    def _kill(self) -> None:
        """End it now. The guest confirms with an exit frame, for which it is not waited forever."""
        if self._signal("KILL") and self._far is not None:
            self._after(KILL_CONFIRM_S, self._far.close)

    def _after(self, seconds: float, do: Callable[[], None]) -> None:
        timer = threading.Timer(seconds, do)
        timer.daemon = True
        self._timers.append(timer)
        timer.start()

    def _signal(self, name: str) -> bool:
        if self._far is None:
            return False
        try:
            self._far.send({"signal": name})
        except OSError:
            return False
        return True
