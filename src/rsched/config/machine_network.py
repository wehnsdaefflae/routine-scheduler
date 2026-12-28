"""The network rule of the instance's virtual machine: what the commands running there may reach.

A rule is a mode and a list, and one means nothing without the other: read under the wrong mode,
or with an entry missing, a list opens what it was written to close. So a rule is taken whole or
not at all — a bad entry is refused by name, never dropped, and a rule that cannot be read is
None, under which nothing may run in the machine.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Literal

from pydantic import ConfigDict, Field, ValidationError, field_validator

from .lenient import ConfigModel, problem_lines

#: `allow`: only what is listed is reachable. `block`: everything is, except what is listed.
NetworkMode = Literal["allow", "block"]

_MAX_HOST_CHARS = 253
_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
#: How a name of several labels ends: no public or private suffix starts with a digit or is one
#: letter long, while a mistyped address does (`192.0.2`, `192.0.2.1-9`, `192.0.2.x`).
_SUFFIX = re.compile(r"[a-z][a-z0-9-]+")
#: A lone label resolvers read as an IPv4 address (`0x7f000001`), or that holds no letter.
_NUMBER = re.compile(r"[0-9-]+|0x[0-9a-f]*")
_FORMS = ("a single address (192.0.2.7), a range in CIDR form (192.0.2.0/24) or a host name "
          "(example.org)")


def _address(text: str) -> str:
    """`text` as one address in its canonical spelling; "" when it is none."""
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return ""
    _refuse_disguised(text, address)
    return str(address)


def _range(text: str) -> str:
    """`text` (which holds a `/`) as one CIDR range in its canonical spelling."""
    base, _, prefix = text.partition("/")
    # `ip_network` also takes a netmask after the slash, which is not CIDR form
    if not (prefix.isascii() and prefix.isdigit()):
        raise ValueError(f"{text!r} is not {_FORMS}")
    try:
        network = ipaddress.ip_network(text, strict=False)
        address = ipaddress.ip_address(base)
    except ValueError as exc:
        raise ValueError(f"{text!r} is not {_FORMS}: {exc}") from None
    _refuse_disguised(text, address)
    if network.network_address != address:
        raise ValueError(f"{text!r} names an address inside a range, not a range — write "
                         f"{str(network)!r} for the range or {str(address)!r} for the address")
    return str(network)


def _refuse_disguised(text: str, address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    """Refuse the IPv6 spellings no packet carries, so a filter would hold a rule that never
    matches: an interface scope, and an IPv4 address written as IPv6.
    """
    if not isinstance(address, ipaddress.IPv6Address):
        return
    if address.scope_id is not None:
        raise ValueError(f"{text!r} names a network interface (%{address.scope_id}) — write the "
                         "address alone")
    if address.ipv4_mapped is not None:
        raise ValueError(f"{text!r} is an IPv4 address written as IPv6 — write it as IPv4")


def _host(text: str) -> str:
    """`text` as a host name in lower case."""
    name = text.lower()
    labels = name.split(".")
    ends_well = (_SUFFIX.fullmatch(labels[-1]) if len(labels) > 1
                 else not _NUMBER.fullmatch(name))
    if (len(name) > _MAX_HOST_CHARS or not ends_well
            or not all(_LABEL.fullmatch(label) for label in labels)):
        raise ValueError(f"{text!r} is not {_FORMS}")
    return name


def canonical_entry(text: str) -> str:
    """One list entry in its canonical spelling: an address, a CIDR range or a host name.
    ValueError naming the entry for anything else — a URL, a port, a wildcard, a range whose
    address lies inside it.
    """
    return _range(text) if "/" in text else _address(text) or _host(text)


class MachineNetwork(ConfigModel):
    """The rule: a mode, which has no default because it decides what the list means, and the
    entries it applies to. A misspelled key is refused, since an ignored one leaves an empty list.
    """

    model_config = ConfigDict(extra="forbid")

    mode: NetworkMode
    entries: list[str] = Field(default_factory=list)

    @field_validator("entries")
    @classmethod
    def _canonical(cls, entries: list[str]) -> list[str]:
        """Every entry judged, so one answer names all that are wrong."""
        out: list[str] = []
        wrong: list[str] = []
        for entry in entries:
            try:
                name = canonical_entry(entry)
            except ValueError as exc:
                wrong.append(str(exc))
                continue
            if name in out:
                wrong.append(f"{entry!r} is listed twice")
            out.append(name)
        if wrong:
            raise ValueError("; ".join(wrong))
        return out


def closed() -> MachineNetwork:
    """The rule of an instance that states none: nothing is reachable."""
    return MachineNetwork(mode="allow")


def read_rule(raw: object) -> tuple[MachineNetwork | None, list[str]]:
    """(rule, problems) for what config.yaml holds under `machine_network`; None for one that
    cannot be read, because any rule put in its place would be a guess about what is closed.
    """
    try:
        return MachineNetwork.model_validate(raw), []
    except ValidationError as exc:
        return None, [f"{line} (the rule is not in effect, and nothing runs in the virtual "
                      "machine until it is corrected)"
                      for line in problem_lines(exc, ("machine_network",))]
