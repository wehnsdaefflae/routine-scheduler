"""What the operator's network rule kept the machine's users from reaching: read from the root
helper, told to the command during which it happened, and kept for the operator to look at. Nothing
here changes the rule.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from .wire import RefusalError

log = logging.getLogger("machine.broker")

KEPT_S = 24 * 3600
#: The newest of one user that are kept: a command can try any number of addresses.
KEPT_PER_USER = 100
#: How many the operator is shown; the console asks every few seconds.
SHOWN = 200


@dataclass(frozen=True)
class Target:
    """Something a command tried to reach: an address with protocol and port, or a host name that
    was not looked up, which has no port.
    """

    to: str
    port: str

    def __str__(self) -> str:
        return f"{self.to} ({self.port})" if self.port else self.to


@dataclass
class _Seen:
    at: float
    reading: int


class Blocked:
    """The blocked attempts of the last day, by user."""

    def __init__(self, read: Callable[[], list[dict]], clock: Callable[[], float]) -> None:
        self._read = read
        self._clock = clock
        self._lock = threading.Lock()
        self._holders: dict[str, str] = {}
        self._seen: dict[str, dict[Target, _Seen]] = {}
        self._reading = 0
        self.error = ""

    def holds(self, address: str, user: str) -> None:
        """From now on `address` is `user`'s."""
        with self._lock:
            self._collect()         # what is still unread was its last holder's
            self._holders[address] = user

    def _collect(self) -> None:
        self._reading += 1
        try:
            rows = self._read()
        except RefusalError as exc:
            self.error = exc.message
            log.warning("what the network rule blocked cannot be read: %s", exc)
            return
        self.error = ""
        for row in rows:
            if user := self._holders.get(row["from"]):
                self._seen.setdefault(user, {})[Target(row["to"], row["port"])] = _Seen(
                    row["at"], self._reading)
        oldest = self._clock() - KEPT_S
        for user, seen in list(self._seen.items()):
            newest = sorted(seen.items(), key=lambda item: item[1].at, reverse=True)
            kept = {t: s for t, s in newest[:KEPT_PER_USER] if s.at >= oldest}
            if kept:
                self._seen[user] = kept
            else:
                del self._seen[user]

    def mark(self) -> int:
        """A moment `since` can name."""
        with self._lock:
            self._collect()
            return self._reading

    def since(self, mark: int, user: str) -> list[str]:
        """What `user` was kept from reaching after `mark`, in words."""
        with self._lock:
            self._collect()
            return sorted(str(target) for target, seen in self._seen.get(user, {}).items()
                          if seen.reading > mark)

    def describe(self) -> list[dict]:
        """The newest that are kept, for the operator, the last one first."""
        with self._lock:
            self._collect()
            rows = [{"user": user, "to": target.to, "port": target.port, "at": seen.at}
                    for user, all_seen in self._seen.items() for target, seen in all_seen.items()]
        return sorted(rows, key=lambda row: row["at"], reverse=True)[:SHOWN]
