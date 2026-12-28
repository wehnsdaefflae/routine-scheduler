"""One user's screen: its session, the way to its picture, and the folders shown on it.

The session (`session/session.sh`) runs in a mount namespace and a process namespace of its own and
on the screens' network link, so a program that a web page took over sees neither the run's
folders nor the environment of the same user's commands.
"""
from __future__ import annotations

import os
import re
import socket
import sys
import threading
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from .cgroups import Group
from .namespace import SESSION_DIR, VNC_DIR
from .system import Program, Space
from .users import User, covers, end_all
from .wire import Channel, Message, RefusedError

SESSION = "/usr/local/lib/rsched-machine/machine/guest/session/session.sh"
#: From the request on. With the closing of what did not open, below what the broker waits, so that
#: it hears the reason.
START_WAIT_S = 50.0
_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,47}")
_NAME_MAX = 48
#: The most folders shown at once.
SHOWN_MAX = 32
_CHUNK = 64 * 1024
#: How long a socket of the user's may take to accept; its owner can leave a full queue there.
_ACCEPT_WAIT_S = 5.0


@dataclass(frozen=True)
class Shown:
    """A folder of the run that the screen's programs see."""

    name: str
    path: str
    rw: bool
    guest_path: str


def mount_name(path: str, wanted: str, taken: Iterable[str]) -> str:
    """The folder's name below ~/mnt: the one asked for, else its own, made safe and unique."""
    base = re.sub(r"[^a-z0-9._-]+", "-", (wanted or Path(path).name).lower())
    base = base.strip("-.")[:_NAME_MAX]
    if not _NAME.fullmatch(base):
        base = "share"
    name, n = base, 2
    while name in taken:
        suffix = f"-{n}"
        name, n = base[:_NAME_MAX - len(suffix)] + suffix, n + 1
    return name


class Screen:
    """An open screen. Made by `start`, which also sees to its end when the session ends."""

    def __init__(self, user: User, space: Space, program: Program, group: Group) -> None:
        self.user, self.space, self.program, self.group = user, space, program, group
        #: Set once it could be seen and driven.
        self.opened = False
        self._shown: dict[str, tuple[Shown, int]] = {}

    # -- the folders shown on it ---------------------------------------------------------------
    def show(self, path: str, *, rw: bool, wanted: str) -> Shown:
        """Mount one of the run's folders at ~/mnt/<name> for the screen's programs. `rw` only
        leaves the choice to the run's own rights, which the host holds.
        """
        tree = self.user.tree
        if tree is None or not any(covers(folder, path) for folder in tree.paths):
            raise RefusedError(f"{path} is not one of this run's folders")
        for shown, _ in self._shown.values():
            if shown.path == path:
                if shown.rw == rw:
                    return shown
                raise RefusedError(f"{path} is shown as ~/mnt/{shown.name} already "
                                   f"({'read-write' if shown.rw else 'read-only'}); unmount it "
                                   "first")
        if len(self._shown) >= SHOWN_MAX:
            raise RefusedError(f"{SHOWN_MAX} folders are shown already; unmount one first")
        name = mount_name(path, wanted, self._shown)
        shown = Shown(name, path, rw, f"{self.user.home}/mnt/{name}")
        made = self.user.space.do("show", into=self.space, uid=self.user.uid, path=path,
                                  target=shown.guest_path, rw=rw)
        self._shown[name] = (shown, made["mount"])
        return shown

    def hide(self, name: str) -> None:
        if name not in self._shown:
            raise RefusedError(f"no folder is mounted as {name!r} "
                               f"(mounted: {', '.join(self._shown) or 'none'})")
        self._take([name])

    def _take(self, names: list[str]) -> None:
        """Hide these, all in one step however many they are."""
        if names:
            self.space.do("hide", shown=[{"target": self._shown[name][0].guest_path,
                                          "id": self._shown[name][1]} for name in names])
        for name in names:
            del self._shown[name]

    def shown(self) -> list[Message]:
        return [asdict(shown) for shown, _ in self._shown.values()]

    def keep_only(self, paths: list[str]) -> None:
        """Hide what lies in none of `paths`: the run may no longer see it."""
        self._take([name for name, (shown, _) in self._shown.items()
                    if not any(covers(folder, shown.path) for folder in paths)])

    # -- its end -------------------------------------------------------------------------------
    def close(self) -> None:
        """End the session and unmount what only it held. `user.changing` is held."""
        end_all(self.group)
        self.user.screen = None
        try:
            self.space.do("close", home=self.user.home)
        finally:
            self.space.release()
            self.program.finish()
            self.group.remove()


def start(user: User) -> bool:
    """Open the user's screen and wait until it can be seen and driven; False when it is open
    already, which is asked before every command that drives it and so opens no connection to it.
    `user.changing` is free during the wait: a session that is slow to open must not hold up a
    change of the user's folders.
    """
    deadline = time.monotonic() + START_WAIT_S
    with user.changing:
        begun = user.screen is None
        screen = user.screen or _begin(user)
        if screen.opened and screen.program.process.poll() is None:
            return False
    try:
        if begun:
            _await_begin(screen, deadline)
        _wait_until_open(screen, deadline)
    except BaseException:
        with user.changing:
            if begun and user.screen is screen:
                screen.close()
        raise
    screen.opened = True
    return begun


def _begin(user: User) -> Screen:
    """Start the user's session. `user.changing` is held."""
    for sock in user.system.screen_sockets(user.uid):
        sock.unlink(missing_ok=True)
    space = user.system.screen_space(user.uid, user.home, user.disk)
    try:
        program, group = user.start(
            {"argv": [SESSION], "cwd": user.home, "env": _environment(user)}, space=space,
            kind="screen")
    except BaseException:
        try:
            space.do("close", home=user.home)
        finally:
            space.release()
        raise
    user.screen = Screen(user, space, program, group)
    return user.screen


def _await_begin(screen: Screen, deadline: float) -> None:
    """Wait for the session's first word, and from then on for its end. What starts it runs within
    the user's limits, so the user's other programs decide how soon that is.
    """
    try:
        first = screen.program.next_status(deadline - time.monotonic())
    except ValueError:              # closed meanwhile, its status with it
        first = None
    finally:
        threading.Thread(target=_close_when_ended, args=(screen,), daemon=True).start()
    if first is not None and "error" in first:
        raise RefusedError(f"the screen's session did not start: {first['error']}")


def _environment(user: User) -> dict[str, str]:
    name = f"u{user.uid}"
    return {"HOME": user.home, "USER": name, "LOGNAME": name, "SHELL": "/bin/bash",
            "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
            "XDG_RUNTIME_DIR": SESSION_DIR, "DESKTOP_VNC_SOCKET": f"{VNC_DIR}/vnc.sock",
            "DESKTOP_AGENT_SOCKET": f"/run/user/{user.uid}/desktop-agent.sock"}


def _wait_until_open(screen: Screen, deadline: float) -> None:
    """Wait for the VNC server and the agent to accept connections."""
    waiting = list(screen.user.system.screen_sockets(screen.user.uid))
    log = "its log is ~/.cache/machine-screen.log in the user's home"
    while waiting:
        try:
            _connect(waiting[0]).close()
            waiting.pop(0)
        except OSError:
            if screen.user.screen is not screen or screen.group.wait_empty(0):
                raise RefusedError(f"the screen's session ended while it opened; {log}") from None
            time.sleep(0.1)
        if waiting and time.monotonic() > deadline:     # also after one that was slow to accept
            raise RefusedError(f"the screen did not open within {START_WAIT_S:g} s; {log}")


def _close_when_ended(screen: Screen) -> None:
    """The session starts its programs again by itself, so its own end is a failure or an order.
    Either way nothing of it may keep the user's disk and folders in use.
    """
    screen.program.process.wait()
    with screen.user.changing:
        if screen.user.screen is screen:
            try:
                screen.close()
            except (OSError, RefusedError) as exc:
                sys.stderr.write(f"the screen of user {screen.user.uid} did not close: {exc}\n")


def stop(user: User) -> None:
    with user.changing:
        if user.screen is not None:
            user.screen.close()


def current(user: User) -> Screen:
    if user.screen is None:
        raise RefusedError(f"user {user.uid} has no screen open")
    return user.screen


def _connect(path: Path) -> socket.socket:
    """Connect to a socket that lies in a folder of the user's, following no link it put there."""
    at = os.open(path, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(_ACCEPT_WAIT_S)
            sock.connect(f"/proc/self/fd/{at}")
            sock.settimeout(None)
        except OSError:
            sock.close()
            raise
        return sock
    finally:
        os.close(at)


def connect(user: User, channel: Channel) -> None:
    """Carry the screen's VNC connection over `channel` until either side closes it."""
    current(user)
    with _connect(user.system.screen_sockets(user.uid)[0]) as vnc:
        channel.send({"ok": True})
        if early := channel.rest():
            vnc.sendall(early)
        back = threading.Thread(target=_copy, args=(channel.sock, vnc), daemon=True)
        back.start()
        _copy(vnc, channel.sock)
        back.join()


def _copy(source: socket.socket, target: socket.socket) -> None:
    """Copy until either end closes, then close both ways of both, which ends the other copy."""
    try:
        while chunk := source.recv(_CHUNK):
            target.sendall(chunk)
    except OSError:
        pass
    for sock in (source, target):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
