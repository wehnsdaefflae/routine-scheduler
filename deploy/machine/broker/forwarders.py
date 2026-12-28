"""The two DNS forwarders the guest asks, one behind each link's gateway, as children of the root
helper. A question carries data to whoever answers for its name, so the commands' forwarder takes
up only the names the operator's rule lists, whenever that rule is a list of what is allowed, and
says which others were asked for.
"""

from __future__ import annotations

import os
import queue
import re
import select
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from .links import COMMANDS, SCREENS, Link

RESOLV_CONF = Path("/etc/resolv.conf")
_STOP_S = 5
#: The guest's host name (deploy/Dockerfile.machine).
GUEST_NAME = "machine"
#: A line about one question: its number, who asked, and what became of it.
_QUESTION = re.compile(r"dnsmasq\[\d+\]: (\d+) ([\d.]+)/\d+ (.*)")
_ASKED = re.compile(r"query\[\w+\] ([\w.-]{1,253}) from ")
_REFUSED = "config error is REFUSED"
#: How many questions may be open, and how many refused names of one asker are held until taken.
_OPEN_MAX, _NAMES_MAX = 512, 200


def words(link: Link, only: Iterable[str] | None, resolv_conf: Path = RESOLV_CONF) -> list[str]:
    """The command line of `link`'s forwarder. It resolves as this container does: every name, or
    those in `only` with what lies below them, refusing all others.
    """
    argv = ["dnsmasq", "--keep-in-foreground", "--pid-file=", "--no-hosts", "--bind-interfaces",
            f"--listen-address={link.gateway}", "--user=nobody"]
    if only is None:
        return [*argv, f"--resolv-file={resolv_conf}"]
    lines = map(str.split, resolv_conf.read_text(encoding="utf-8").splitlines())
    servers = [line[1] for line in lines if len(line) > 1 and line[0] == "nameserver"]
    names = sorted(only)
    if names and not servers:
        raise OSError(f"{resolv_conf} names no name server")
    # Its own name is looked up by many a program, and is nothing the rule keeps from anybody.
    return [*argv, "--no-resolv", "--log-queries=extra", "--log-facility=-",
            f"--address=/{GUEST_NAME}/127.0.1.1",
            *(f"--server=/{n}/{at}" for n in names for at in servers)]


class Refused:
    """The names a forwarder did not look up, from what it writes about each question."""

    def __init__(self, fd: int, clock: Callable[[], float] = time.time) -> None:
        self._fd = fd
        self._clock = clock
        self._lock = threading.Lock()
        self._half = b""
        self._open: dict[str, str] = {}
        self._names: dict[str, dict[str, float]] = {}
        os.set_blocking(fd, False)
        threading.Thread(target=self._follow, daemon=True).start()

    def _follow(self) -> None:
        """Read all the time: a forwarder whose pipe is full answers nobody."""
        while self._drain():
            select.select([self._fd], [], [])

    def _drain(self) -> bool:
        """Take in all that was written; False after its end."""
        with self._lock:
            while True:
                try:
                    got = os.read(self._fd, 65536)
                except BlockingIOError:
                    return True
                if not got:
                    return False
                *lines, self._half = (self._half + got).split(b"\n")
                for line in lines:
                    self._note(line.decode("utf-8", "replace"))

    def _note(self, line: str) -> None:
        question = _QUESTION.fullmatch(line)
        if question is None:
            sys.stderr.write(f"{line}\n")
            return
        number, who, what = question.groups()
        if asked := _ASKED.match(what):
            self._open[number] = asked[1]
            if len(self._open) > _OPEN_MAX:
                del self._open[next(iter(self._open))]
        elif what.startswith(_REFUSED) and (name := self._open.pop(number, None)):
            names = self._names.setdefault(who, {})
            if name in names or len(names) < _NAMES_MAX:
                names[name] = self._clock()

    def take(self) -> list[dict]:
        """The names since this was last asked, in the form of `links.take_blocked`."""
        self._drain()
        with self._lock:
            names, self._names = self._names, {}
        return [{"from": who, "to": name, "port": "", "at": at}
                for who, asked in names.items() for name, at in asked.items()]


class Forwarders:
    """Both of them, each replaced only when it has to answer otherwise."""

    def __init__(self, compose: Callable[[Link, Iterable[str] | None], list[str]] = words) -> None:
        self._compose = compose
        self._lock = threading.Lock()
        self._running: dict[Link, subprocess.Popen] = {}
        self._ended: queue.Queue[str] = queue.Queue()
        self._refused: Refused | None = None
        #: Of forwarders that were replaced, until they are taken.
        self._left: list[dict] = []

    def start(self) -> None:
        """Start both, the commands' answering nothing until there is a rule."""
        self._serve(SCREENS, None)
        self.follow("closed", ())

    def follow(self, mode: str, names: Iterable[str]) -> None:
        """Bring the commands' forwarder to the rule; OSError when it cannot be."""
        self._serve(COMMANDS, None if mode == "block" else names if mode == "allow" else ())

    def _serve(self, link: Link, only: Iterable[str] | None) -> None:
        argv = self._compose(link, only)
        with self._lock:
            old = self._running.get(link)
            if old is not None and old.args == argv:
                return
            if old is not None:
                del self._running[link]         # its end is wanted
                old.terminate()
                try:
                    old.wait(_STOP_S)
                except subprocess.TimeoutExpired:
                    old.kill()
                    old.wait()
            self._running[link] = new = subprocess.Popen(
                argv, stdin=subprocess.DEVNULL,
                stderr=subprocess.PIPE if link is COMMANDS else None)
            if new.stderr is not None:
                if self._refused is not None:
                    self._left += self._refused.take()
                self._refused = Refused(os.dup(new.stderr.fileno()))
                new.stderr.close()
        threading.Thread(target=self._watch, args=(link, new), daemon=True).start()

    def _watch(self, link: Link, proc: subprocess.Popen) -> None:
        code = proc.wait()
        with self._lock:
            wanted = self._running.get(link) is proc
        if wanted:
            self._ended.put(f"the DNS forwarder of {link.tap} ended with code {code}")

    def take_refused(self) -> list[dict]:
        """The names the commands were not told an address of, since this was last asked."""
        with self._lock:
            left, self._left = self._left, []
            return left + (self._refused.take() if self._refused is not None else [])

    def wait(self) -> str:
        """Return when one of them ended by itself, with the words for it."""
        return self._ended.get()
