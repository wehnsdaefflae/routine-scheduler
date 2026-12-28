"""One command of a user, relayed over the connection that asked for it.

The broker reads one order: `started`, the output in the order each stream produced it, `exit`.
Nothing of a command outlives its connection, and nothing outlives the command itself: its group is
killed when either ends.
"""
from __future__ import annotations

import base64
import signal
import threading
from typing import IO

from .cgroups import Group
from .system import Program
from .users import KILL_WAIT_S, User
from .wire import Channel, Message, RefusedError

#: The most output one frame carries, before encoding.
FRAME_MAX = 64 * 1024


def run(user: User, request: Message, channel: Channel) -> None:
    """Run `request` (`argv`, `cwd`, `env`, `spec`) to its end. A refusal means it never ran."""
    argv = user.system.jailed(request["spec"], request["argv"])
    program, group = user.start({"argv": argv, "cwd": request["cwd"], "env": request["env"]})
    threading.Thread(target=_obey, args=(channel, group), daemon=True).start()
    try:
        first = program.next_status()
        if first is None:
            raise RefusedError("the command was ended before it ran")
        if "error" in first:
            raise RefusedError(f"the command did not start: {first['error']}")
        channel.send({"started": True})
        _relay(program, group, channel)
        ended = program.next_status() or {"exit": {"code": None, "signal": int(signal.SIGKILL)}}
        channel.send(ended)
    finally:
        group.kill()
        group.wait_empty(KILL_WAIT_S)
        program.finish()
        group.remove()


def _obey(channel: Channel, group: Group) -> None:
    """Pass the caller's signals on until the connection closes, which kills the command. So does
    a message that is none: a caller that cannot be understood cannot stop its command either.
    """
    try:
        while (message := channel.read()) is not None:
            if message == {"signal": "TERM"}:
                group.terminate()
            elif message == {"signal": "KILL"}:
                group.kill()
            else:
                break
    except (OSError, RefusedError):
        pass
    group.kill()


def _relay(program: Program, group: Group, channel: Channel) -> None:
    """Send both streams until each has ended."""
    streams = (("stdout", program.process.stdout), ("stderr", program.process.stderr))
    pumps = [threading.Thread(target=_pump, args=(name, stream, group, channel), daemon=True)
             for name, stream in streams if stream is not None]
    for pump in pumps:
        pump.start()
    for pump in pumps:
        pump.join()


def _pump(name: str, stream: IO[bytes], group: Group, channel: Channel) -> None:
    reachable = True
    while chunk := stream.read1(FRAME_MAX):  # type: ignore[attr-defined]
        if reachable:
            try:
                channel.send({name: base64.b64encode(chunk).decode("ascii")})
            except OSError:
                reachable = False
                group.kill()                # the rest is read, so that the stream can end
