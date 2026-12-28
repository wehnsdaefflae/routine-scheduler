"""The operator's network rule kept in force: read from the settings, its host names turned into
addresses again and again, and handed to the root helper whenever the result changed.

A filter knows addresses only, so a name means what it resolves to. Under `block` an address a
name had once stays blocked while the rule stands, because an answer that rotates would otherwise
open what the operator closed, and the link is closed while a name's address was never learned;
under `allow` only the latest answer counts.
"""

from __future__ import annotations

import logging
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import NoReturn

from .config import NetworkRule, Settings, is_address, is_host
from .helper import Helper
from .links import CLOSED
from .wire import RefusalError

log = logging.getLogger("machine.broker")

RESOLVE_EVERY_S = 60


#: The answers that say a name has no address; any other failure says nothing about the name.
_NO_ADDRESS = (socket.EAI_NONAME, socket.EAI_NODATA)


def lookup(name: str) -> set[str] | None:
    """The IPv4 addresses of a host name; empty when it has none, None when nobody could say."""
    try:
        found = socket.getaddrinfo(name, None, socket.AF_INET, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        return set() if exc.errno in _NO_ADDRESS else None
    except OSError:
        return None
    except UnicodeError:
        return set()                    # no name server can hold such a name
    return {str(row[4][0]) for row in found}


@dataclass
class Resolved:
    """One rule as addresses: what the filter gets, and what of the rule it does not hold."""

    addresses: set[str] = field(default_factory=set)
    unresolved: list[str] = field(default_factory=list)
    #: Those of `unresolved` about which no name server gave an answer.
    unknown: list[str] = field(default_factory=list)
    without_effect: list[str] = field(default_factory=list)


def resolve(rule: NetworkRule, find: Callable[[str], set[str] | None] = lookup) -> Resolved:
    """`rule` with its names looked up now."""
    out = Resolved()
    for entry in rule.entries:
        if not is_address(entry):
            found = find(entry)
            out.addresses |= found or set()
            if not found:
                out.unresolved.append(entry)
            if found is None:
                out.unknown.append(entry)
        elif ":" in entry:
            out.without_effect.append(entry)        # the guest has no IPv6 at all
        else:
            out.addresses.add(entry)
    return out


class Network:
    """The commands' link: closed until a rule is in force, and whenever there is none."""

    def __init__(self, settings: Callable[[], Settings], helper: Helper,
                 clock: Callable[[], float],
                 find: Callable[[str], set[str] | None] = lookup) -> None:
        self._settings = settings
        self._helper = helper
        self._clock = clock
        self._find = find
        self._lock = threading.Lock()
        self._rule: NetworkRule | None = None
        self._resolved = Resolved()
        self._resolved_at = 0.0
        self._in_force: tuple[str, frozenset[str], tuple[str, ...]] | None = None
        self.error = ""

    def refresh(self) -> None:
        """Bring the filter to the operator's rule. RefusalError when the rule cannot be read or
        what it blocks cannot be learned, and the link is then closed, or when the filter did not
        take it.
        """
        with self._lock:
            try:
                rule = self._settings().network
            except RefusalError as exc:
                self._close(exc)
            now = self._clock()
            if rule != self._rule:
                fresh = resolve(rule, self._find)
                if rule.mode == "block" and fresh.unknown:
                    self._close(RefusalError(
                        "refused", "the network rule blocks host names whose addresses cannot be "
                                   "looked up right now, so what must stay closed is not known: "
                                   f"{', '.join(fresh.unknown)}"))
                self._rule, self._resolved, self._resolved_at = rule, fresh, now
            elif now - self._resolved_at >= RESOLVE_EVERY_S:
                fresh = resolve(rule, self._find)
                if rule.mode == "block":
                    fresh.addresses |= self._resolved.addresses
                self._resolved, self._resolved_at = fresh, now
            self._apply(rule.mode, self._resolved.addresses,
                        tuple(entry for entry in rule.entries if is_host(entry)))
            self.error = ""

    def _close(self, why: RefusalError) -> NoReturn:
        """Let nothing through, and say why. The next refresh starts from the rule again."""
        self._rule, self._resolved = None, Resolved()
        self.error = why.message
        self._apply(CLOSED, set())
        raise why

    def _apply(self, mode: str, addresses: set[str], names: tuple[str, ...] = ()) -> None:
        wanted = (mode, frozenset(addresses), names)
        if wanted == self._in_force:
            return
        self._in_force = None
        try:
            self._helper.firewall(mode, sorted(addresses), names)
        except RefusalError as exc:
            self.error = exc.message
            raise
        self._in_force = wanted
        log.info("the commands' link: %s, %d address(es)", mode, len(addresses))

    def describe(self) -> dict:
        """What is in force, for the operator."""
        rule = self._rule
        return {"applied": self._in_force is not None and rule is not None,
                "mode": self._in_force[0] if self._in_force else "",
                "entries": len(rule.entries) if rule else 0,
                "unresolved": self._resolved.unresolved,
                "without_effect": self._resolved.without_effect, "error": self.error}
