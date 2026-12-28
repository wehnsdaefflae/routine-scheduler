"""A user's own two networks: one for its commands, one for its screen, each with a `localhost`
that nobody else reaches.

Each is a network namespace with one device on the link of its kind. The devices are macvlans in
private mode, which the kernel lets talk to the gateway and never to each other, so the filter
outside the guest is the only way from one user to anywhere, and knows each by its address.
"""
from __future__ import annotations

import ipaddress
import json
from collections.abc import Callable
from pathlib import Path

from .wire import Message, RefusedError

#: Written by `machine.guest.boot` once both links are up: device and gateway of each kind.
LINKS = Path("/run/rsched-machine/links.json")
NAMESPACES = Path("/run/netns")
KINDS = ("commands", "screens")
#: Not a name of the links' own: the kernel looks for it where the link is, not where it will be.
DEVICE = "net0"
#: Before the last byte of a device's own hardware address, which follows from its IP address: the
#: gateway may remember the address's last holder.
_MAC = {"commands": "52:54:00:d5:02", "screens": "52:54:00:d5:03"}
#: A new namespace starts from the kernel's own settings, not from what the system set at boot.
_SETTINGS = ("net.ipv6.conf.all.disable_ipv6=1", "net.ipv6.conf.default.disable_ipv6=1",
             "net.ipv4.ping_group_range=0 2147483647")


def namespace(uid: int, kind: str) -> Path:
    """The file that stands for the user's network of this kind."""
    return NAMESPACES / f"{kind}-{uid}"


def up() -> bool:
    """Whether the guest's links are there to be shared."""
    return LINKS.exists()


def add(uid: int, addresses: Message, run: Callable[..., None], links: Path = LINKS) -> None:
    """Make both networks of `uid`, which holds `addresses` by kind. What an ended attempt left is
    removed first.
    """
    remove(uid, run)
    told = json.loads(links.read_text(encoding="utf-8"))
    for kind in KINDS:
        name, link = namespace(uid, kind).name, told[kind]
        own = _own(addresses[kind], link["gateway"])
        ip = ("ip", "-n", name)
        run("ip", "netns", "add", name)
        run("ip", "netns", "exec", name, "sysctl", "-q", "-e", "-w", *_SETTINGS)
        run("ip", "link", "add", "link", link["device"], "name", DEVICE, "address",
            f"{_MAC[kind]}:{own.packed[-1]:02x}", "netns", name, "type", "macvlan",
            "mode", "private")
        run(*ip, "link", "set", "lo", "up")
        run(*ip, "address", "add", own.with_prefixlen, "dev", DEVICE)
        run(*ip, "link", "set", DEVICE, "up")
        run(*ip, "route", "add", "default", "via", link["gateway"].partition("/")[0])


def _own(address: str, gateway: str) -> ipaddress.IPv4Interface:
    """The user's address with the link's prefix. RefusedError for one that is not a user's."""
    link = ipaddress.IPv4Interface(gateway)
    try:
        own = ipaddress.IPv4Interface(f"{address}/{link.network.prefixlen}")
    except ValueError:
        raise RefusedError(f"{address!r} is no address") from None
    if own.network != link.network or own.ip in (
            link.ip, link.network.network_address, link.network.broadcast_address):
        raise RefusedError(f"{address} is no user's address on the link {gateway}")
    return own


def remove(uid: int, run: Callable[..., None]) -> None:
    """Remove both networks. The device goes first: a namespace is taken apart later, and until
    then the address would be in use.
    """
    for kind in KINDS:
        place = namespace(uid, kind)
        if not place.exists():
            continue
        if _has_device(place.name, run):
            run("ip", "-n", place.name, "link", "delete", DEVICE)
        run("ip", "netns", "delete", place.name)


def _has_device(name: str, run: Callable[..., None]) -> bool:
    try:
        run("ip", "-n", name, "link", "show", DEVICE)
    except RefusedError:
        return False
    return True
