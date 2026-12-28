"""The two DNS forwarders the guest asks, one behind each link's gateway, as children of the root
helper. A question carries data to whoever answers for its name, so the commands' forwarder takes
up only the names the operator's rule lists, whenever that rule is a list of what is allowed.
"""

from __future__ import annotations

import queue
import subprocess
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

from .links import COMMANDS, SCREENS, Link

RESOLV_CONF = Path("/etc/resolv.conf")
_STOP_S = 5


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
    return [*argv, "--no-resolv", *(f"--server=/{n}/{at}" for n in names for at in servers)]


class Forwarders:
    """Both of them, each replaced only when it has to answer otherwise."""

    def __init__(self, compose: Callable[[Link, Iterable[str] | None], list[str]] = words) -> None:
        self._compose = compose
        self._lock = threading.Lock()
        self._running: dict[Link, subprocess.Popen] = {}
        self._ended: queue.Queue[str] = queue.Queue()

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
            self._running[link] = new = subprocess.Popen(argv, stdin=subprocess.DEVNULL)
        threading.Thread(target=self._watch, args=(link, new), daemon=True).start()

    def _watch(self, link: Link, proc: subprocess.Popen) -> None:
        code = proc.wait()
        with self._lock:
            wanted = self._running.get(link) is proc
        if wanted:
            self._ended.put(f"the DNS forwarder of {link.tap} ended with code {code}")

    def wait(self) -> str:
        """Return when one of them ended by itself, with the words for it."""
        return self._ended.get()
