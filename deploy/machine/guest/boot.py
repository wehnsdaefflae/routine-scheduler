"""Give the booting guest its identity, which the broker writes on the kernel command line.

    rsched.commands=<address>/30,<gateway>  rsched.screens=<address>/30,<gateway>  rsched.tz=<zone>

The links are told apart by their hardware address. The screens' link moves into a network
namespace of its own, where every screen's processes run: what a web page starts there has no way
onto the commands' link. Each gateway also answers DNS. IPv6 is off, because nothing outside the
guest filters it.
"""
from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

#: The hardware addresses the broker gives the two links.
COMMANDS_MAC = "52:54:00:d5:01:01"
SCREENS_MAC = "52:54:00:d5:01:02"
SCREENS = "screens"
DEVICE_WAIT_S = 15.0
_ZONES = Path("/usr/share/zoneinfo")


@dataclass(frozen=True)
class Link:
    """One network link: its own address with the prefix, and its gateway."""

    address: str
    gateway: str


@dataclass(frozen=True)
class Identity:
    """What this boot was told."""

    commands: Link
    screens: Link
    zone: str


def identity(cmdline: str) -> Identity:
    """Read the kernel command line. Raises ValueError when a link is missing."""
    told = dict(word.removeprefix("rsched.").split("=", 1) for word in cmdline.split()
                if word.startswith("rsched.") and "=" in word)

    def link(name: str) -> Link:
        address, comma, gateway = told.get(name, "").partition(",")
        if not address or not comma or not gateway:
            raise ValueError(f"the kernel command line has no rsched.{name}=ADDRESS/PREFIX,GATEWAY")
        return Link(address, gateway)

    return Identity(link("commands"), link("screens"), told.get("tz", ""))


def link_commands(device: str, link: Link, namespace: str = "") -> list[list[str]]:
    """The `ip` commands that bring one link up, in a network namespace when one is named."""
    ip = ["ip", "-n", namespace] if namespace else ["ip"]
    moved = [["ip", "link", "set", device, "netns", namespace]] if namespace else []
    return [*moved, [*ip, "link", "set", "lo", "up"],
            [*ip, "address", "replace", link.address, "dev", device],
            [*ip, "link", "set", device, "up"],
            [*ip, "route", "replace", "default", "via", link.gateway, "dev", device]]


def device_of(mac: str, devices: Path = Path("/sys/class/net")) -> str | None:
    """The network device with this hardware address, or None while there is none."""
    for listed in sorted(devices.iterdir()):
        if (listed / "address").read_text(encoding="ascii").strip().lower() == mac:
            return listed.name
    return None


def _await_device(mac: str) -> str:
    """The device with this address, once its driver has loaded."""
    deadline = time.monotonic() + DEVICE_WAIT_S
    while (device := device_of(mac)) is None:
        if time.monotonic() > deadline:
            raise SystemExit(f"no network device has the address {mac}")
        time.sleep(0.05)
    return device


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    path.write_text(text, encoding="utf-8")


def main() -> int:
    told = identity(Path("/proc/cmdline").read_text(encoding="utf-8"))
    commands, screens = _await_device(COMMANDS_MAC), _await_device(SCREENS_MAC)
    no_ipv6 = ["sysctl", "-q", "-w", "net.ipv6.conf.all.disable_ipv6=1",
               "net.ipv6.conf.default.disable_ipv6=1"]
    for argv in (no_ipv6, ["ip", "netns", "add", SCREENS],
                 ["ip", "netns", "exec", SCREENS, *no_ipv6],
                 *link_commands(commands, told.commands),
                 *link_commands(screens, told.screens, SCREENS)):
        # A guest without IPv6 in its kernel has no such setting, which is as good.
        subprocess.run(argv, check="sysctl" not in argv, timeout=30)
    _write(Path("/etc/resolv.conf"), f"nameserver {told.commands.gateway}\n")
    _write(Path(f"/etc/netns/{SCREENS}/resolv.conf"), f"nameserver {told.screens.gateway}\n")
    if told.zone and (zone := _ZONES / told.zone).is_file() and ".." not in told.zone:
        Path("/etc/localtime").unlink(missing_ok=True)
        Path("/etc/localtime").symlink_to(zone)
        _write(Path("/etc/timezone"), f"{told.zone}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
