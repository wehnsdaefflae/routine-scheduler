"""The guest's two network links and what may pass them, enforced in the container's own network
namespace where the guest cannot reach.

Every logged-in user has an address of its own on each link, so what is refused can be told to whom
it concerns. COMMANDS is the link the routines' commands use; the operator's rule decides what it
reaches, and what it keeps from them is written down (`take_blocked`). SCREENS carries the browsers
and programs on the routines' screens: the internet, never a private address. Nothing passes from
one link to the other or from one user to another, and into this container only DNS, to the link's
own gateway: what the other link's may ask is not this one's to ask.
"""

from __future__ import annotations

import ipaddress
import subprocess
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass


@dataclass(frozen=True)
class Link:
    """One tap device and its network: the container's own address there, and the users'. `mac` is
    the guest's end, `tap_mac` this container's.
    """

    tap: str
    mac: str
    tap_mac: str
    interface: ipaddress.IPv4Interface

    @property
    def gateway(self) -> str:
        return str(self.interface.ip)

    def address(self, place: int) -> str:
        """The address of the user that holds `place`."""
        return str(self.interface.network[place])


COMMANDS = Link("mchcmd", mac="52:54:00:d5:01:01", tap_mac="52:54:00:d5:00:01",
                interface=ipaddress.IPv4Interface("192.168.249.1/25"))
SCREENS = Link("mchscr", mac="52:54:00:d5:01:02", tap_mac="52:54:00:d5:00:02",
               interface=ipaddress.IPv4Interface("192.168.249.129/25"))
LINKS = (COMMANDS, SCREENS)
#: The users' places on each link: all but the network's own address, the gateway and broadcast.
PLACES = range(2, 127)
_SUBNET = "192.168.249.0/24"

#: Every IPv4 range that is not the public internet.
PRIVATE = ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
           "172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15", "224.0.0.0/4",
           "240.0.0.0/4")

#: The commands' link before the operator's rule is known, and when it cannot be read.
CLOSED = "closed"
MODES = ("allow", "block", CLOSED)

#: What the operator's rule refused, as (user's address, protocol and port, destination). The second
#: set takes the first one's place while it is read. Full, each forgets an entry for the new one.
BLOCKED, _BLOCKED_READ = "machine-blocked", "machine-blocked-read"
BLOCKED_KEPT_S = 24 * 3600
_SET = ["hash:ip,port,ip", "family", "inet", "timeout", str(BLOCKED_KEPT_S), "maxelem", "4096",
        "forceadd"]


def rules(mode: str, addresses: Iterable[str]) -> str:
    """The whole filter as one `iptables-restore --noflush` input, which the kernel takes in one
    step: there is no moment in which half a rule holds. ValueError for a mode or an address that is
    none, IPv6 included.
    """
    if mode not in MODES:
        raise ValueError(f"{mode!r} is no network mode")
    nets = sorted({ipaddress.IPv4Network(a) for a in addresses})
    refused = "MACHINE-NO"
    listed, rest = ("ACCEPT", refused) if mode == "allow" else (refused, "ACCEPT")
    if mode == CLOSED:
        nets, rest = [], refused
    lines = [
        "*filter",
        ":FORWARD DROP [0:0]",
        *(f":{chain} - [0:0]" for chain in ("MACHINE-FWD", "MACHINE-CMD", "MACHINE-SCR",
                                            "MACHINE-IN", refused)),
        # First: `block` would let the users reach each other through their gateway.
        "-A MACHINE-FWD -i mch+ -o mch+ -j DROP",
        "-A MACHINE-FWD -o mch+ -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT",
        "-A MACHINE-FWD -o mch+ -j DROP",
        f"-A MACHINE-FWD -i {COMMANDS.tap} -s {COMMANDS.interface.network} -j MACHINE-CMD",
        f"-A MACHINE-FWD -i {SCREENS.tap} -s {SCREENS.interface.network} -j MACHINE-SCR",
        "-A MACHINE-FWD -i mch+ -j DROP",
        *(f"-A MACHINE-CMD -d {net} -j {listed}" for net in nets),
        f"-A MACHINE-CMD -j {rest}",
        *(f"-A MACHINE-SCR -d {net} -j DROP" for net in PRIVATE),
        "-A MACHINE-SCR -j ACCEPT",
        f"-A {refused} -j SET --add-set {BLOCKED} src,dst,dst --exist",
        # Answered, not dropped: a command that waits for its timeout costs its run the time.
        f"-A {refused} -j REJECT --reject-with icmp-admin-prohibited",
        "-A MACHINE-IN -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT",
        *(f"-A MACHINE-IN -i {link.tap} -d {link.gateway}/32 -p {proto} --dport 53 -j ACCEPT"
          for link in LINKS for proto in ("udp", "tcp")),
        "-A MACHINE-IN -j DROP",
        "COMMIT",
    ]
    return "\n".join(lines) + "\n"


def _run(argv: list[str], *, text: str | None = None) -> str:
    done = subprocess.run(argv, input=text, capture_output=True, text=True, timeout=30,
                          check=False)
    if done.returncode:
        raise OSError(f"{' '.join(argv[:4])}: {done.stderr.strip()[:300]}")
    return done.stdout


def take_blocked(run: Callable = _run, clock: Callable[[], float] = time.time) -> Iterator[dict]:
    """What the rule refused since this was last asked: who (`from`), what (`to`, `port`), when."""
    run(["ipset", "swap", BLOCKED, _BLOCKED_READ])
    listed, now = run(["ipset", "save", _BLOCKED_READ]), clock()
    run(["ipset", "flush", _BLOCKED_READ])
    for line in listed.splitlines():
        words = line.split()
        if words[:1] == ["add"]:
            source, port, to = words[2].split(",")
            left = int(words[words.index("timeout") + 1])
            yield {"from": source, "to": to, "port": port.replace(":", " "),
                   "at": now - (BLOCKED_KEPT_S - left)}


def apply(mode: str, addresses: Iterable[str], run: Callable = _run) -> None:
    """Put the rule into force; OSError when the kernel does not take it, the old one then holds."""
    run(["iptables-restore", "--noflush", "--wait", "10"], text=rules(mode, addresses))


def bring_up(user: str, run: Callable = _run) -> None:
    """Make both links for `user`'s hypervisor, closed for commands, before any guest exists. The
    jumps are appended, never flushed: Docker's resolver keeps its own rules in this namespace.
    """
    for link in LINKS:
        run(["ip", "tuntap", "add", "dev", link.tap, "mode", "tap", "user", user])
        # Fixed, because a snapshot remembers it. The hypervisor would set back a different one,
        # which only root may do, and a machine that an earlier container saved could not go on.
        run(["ip", "link", "set", link.tap, "address", link.tap_mac])
        run(["ip", "addr", "replace", link.interface.with_prefixlen, "dev", link.tap])
        run(["ip", "link", "set", link.tap, "up"])
    for name in (BLOCKED, _BLOCKED_READ):
        run(["ipset", "create", name, *_SET, "-exist"])
    apply(CLOSED, (), run)
    run(["iptables", "-A", "FORWARD", "-j", "MACHINE-FWD"])
    run(["iptables", "-A", "INPUT", "-i", "mch+", "-j", "MACHINE-IN"])
    run(["iptables", "-t", "nat", "-A", "POSTROUTING", "-s", _SUBNET, "!", "-o", "mch+",
         "-j", "MASQUERADE"])
    run(["ip6tables", "-P", "FORWARD", "DROP"])
    run(["ip6tables", "-A", "INPUT", "-i", "mch+", "-j", "DROP"])
