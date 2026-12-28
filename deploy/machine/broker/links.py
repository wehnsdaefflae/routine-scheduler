"""The guest's two network links and what may pass them, enforced in the container's own network
namespace where the guest cannot reach.

COMMANDS is the link the routines' commands use; the operator's rule decides what it reaches.
SCREENS carries the browsers and programs on the routines' screens: the internet, never a private
address. Nothing passes from one link to the other, and into this container only DNS, to the
link's own gateway: what the other link's may ask is not this one's to ask.
"""

from __future__ import annotations

import ipaddress
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Link:
    """One tap device and the /30 between the container and the guest."""

    tap: str
    mac: str
    guest: str
    gateway: str


COMMANDS = Link("mchcmd", "52:54:00:d5:01:01", "192.168.249.2", "192.168.249.1")
SCREENS = Link("mchscr", "52:54:00:d5:01:02", "192.168.249.6", "192.168.249.5")
LINKS = (COMMANDS, SCREENS)
_SUBNET = "192.168.249.0/24"

#: Every IPv4 range that is not the public internet.
PRIVATE = ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
           "172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15", "224.0.0.0/4",
           "240.0.0.0/4")

#: The commands' link before the operator's rule is known, and when it cannot be read.
CLOSED = "closed"
MODES = ("allow", "block", CLOSED)


def rules(mode: str, addresses: Iterable[str]) -> str:
    """The whole filter as one `iptables-restore --noflush` input, which the kernel takes in one
    step: there is no moment in which half a rule holds. ValueError for a mode or an address that is
    none, IPv6 included.
    """
    if mode not in MODES:
        raise ValueError(f"{mode!r} is no network mode")
    nets = sorted({ipaddress.IPv4Network(a) for a in addresses})
    listed, rest = ("ACCEPT", "DROP") if mode == "allow" else ("DROP", "ACCEPT")
    if mode == CLOSED:
        nets, rest = [], "DROP"
    lines = [
        "*filter",
        ":FORWARD DROP [0:0]",
        *(f":{chain} - [0:0]" for chain in ("MACHINE-FWD", "MACHINE-CMD", "MACHINE-SCR",
                                            "MACHINE-IN")),
        # First: two guests' links are both private, and `block` would let one reach the other.
        "-A MACHINE-FWD -i mch+ -o mch+ -j DROP",
        "-A MACHINE-FWD -o mch+ -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT",
        "-A MACHINE-FWD -o mch+ -j DROP",
        f"-A MACHINE-FWD -i {COMMANDS.tap} -s {COMMANDS.guest}/32 -j MACHINE-CMD",
        f"-A MACHINE-FWD -i {SCREENS.tap} -s {SCREENS.guest}/32 -j MACHINE-SCR",
        "-A MACHINE-FWD -i mch+ -j DROP",
        *(f"-A MACHINE-CMD -d {net} -j {listed}" for net in nets),
        f"-A MACHINE-CMD -j {rest}",
        *(f"-A MACHINE-SCR -d {net} -j DROP" for net in PRIVATE),
        "-A MACHINE-SCR -j ACCEPT",
        "-A MACHINE-IN -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT",
        *(f"-A MACHINE-IN -i {link.tap} -d {link.gateway}/32 -p {proto} --dport 53 -j ACCEPT"
          for link in LINKS for proto in ("udp", "tcp")),
        "-A MACHINE-IN -j DROP",
        "COMMIT",
    ]
    return "\n".join(lines) + "\n"


def _run(argv: list[str], *, text: str | None = None) -> None:
    done = subprocess.run(argv, input=text, capture_output=True, text=True, timeout=30,
                          check=False)
    if done.returncode:
        raise OSError(f"{' '.join(argv[:4])}: {done.stderr.strip()[:300]}")


def apply(mode: str, addresses: Iterable[str], run: Callable = _run) -> None:
    """Put the rule into force; OSError when the kernel does not take it, the old one then holds."""
    run(["iptables-restore", "--noflush", "--wait", "10"], text=rules(mode, addresses))


def bring_up(user: str, run: Callable = _run) -> None:
    """Make both links for `user`'s hypervisor, closed for commands, before any guest exists. The
    jumps are appended, never flushed: Docker's resolver keeps its own rules in this namespace.
    """
    for link in LINKS:
        run(["ip", "tuntap", "add", "dev", link.tap, "mode", "tap", "user", user])
        run(["ip", "addr", "replace", f"{link.gateway}/30", "dev", link.tap])
        run(["ip", "link", "set", link.tap, "up"])
    apply(CLOSED, (), run)
    run(["iptables", "-A", "FORWARD", "-j", "MACHINE-FWD"])
    run(["iptables", "-A", "INPUT", "-i", "mch+", "-j", "MACHINE-IN"])
    run(["iptables", "-t", "nat", "-A", "POSTROUTING", "-s", _SUBNET, "!", "-o", "mch+",
         "-j", "MASQUERADE"])
    run(["ip6tables", "-P", "FORWARD", "DROP"])
    run(["ip6tables", "-A", "INPUT", "-i", "mch+", "-j", "DROP"])
