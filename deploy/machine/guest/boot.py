"""Give the booting guest its identity, which the broker writes on the kernel command line.

    rsched.commands=<gateway>/<prefix>  rsched.screens=<gateway>/<prefix>  rsched.tz=<zone>

The links are told apart by their hardware address. The guest itself has no address on either: each
user gets its own on both at its log-in (`supervisor/links.py`). Each gateway also answers DNS. IPv6
is off, because nothing outside the guest filters it.
"""
from __future__ import annotations

import ipaddress
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

#: The hardware addresses the broker gives the two links.
COMMANDS_MAC = "52:54:00:d5:01:01"
SCREENS_MAC = "52:54:00:d5:01:02"
LINKS = Path("/run/rsched-machine/links.json")
SCREENS_RESOLVER = Path("/etc/rsched-machine/screens-resolv.conf")
DEVICE_WAIT_S = 15.0
_ZONES = Path("/usr/share/zoneinfo")


@dataclass(frozen=True)
class Identity:
    """What this boot was told: each link's gateway with the link's prefix, and the time zone."""

    commands: str
    screens: str
    zone: str


def identity(cmdline: str) -> Identity:
    """Read the kernel command line. Raises ValueError when a link is missing."""
    told = dict(word.removeprefix("rsched.").split("=", 1) for word in cmdline.split()
                if word.startswith("rsched.") and "=" in word)

    def link(name: str) -> str:
        try:
            return ipaddress.IPv4Interface(told[name]).with_prefixlen
        except (KeyError, ValueError):
            raise ValueError("the kernel command line has no "
                             f"rsched.{name}=GATEWAY/PREFIX") from None

    return Identity(link("commands"), link("screens"), told.get("tz", ""))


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


def _resolver(gateway: str) -> str:
    return f"nameserver {gateway.partition('/')[0]}\n"


def main() -> int:
    told = identity(Path("/proc/cmdline").read_text(encoding="utf-8"))
    commands, screens = _await_device(COMMANDS_MAC), _await_device(SCREENS_MAC)
    # A guest without IPv6 in its kernel has no such setting, which is as good.
    subprocess.run(["sysctl", "-q", "-w", "net.ipv6.conf.all.disable_ipv6=1",
                    "net.ipv6.conf.default.disable_ipv6=1"], check=False, timeout=30)
    for device in (commands, screens):
        subprocess.run(["ip", "link", "set", device, "up"], check=True, timeout=30)
    _write(Path("/etc/resolv.conf"), _resolver(told.commands))
    _write(SCREENS_RESOLVER, _resolver(told.screens))
    if told.zone and (zone := _ZONES / told.zone).is_file() and ".." not in told.zone:
        Path("/etc/localtime").unlink(missing_ok=True)
        Path("/etc/localtime").symlink_to(zone)
        _write(Path("/etc/timezone"), f"{told.zone}\n")
    # Last, whole or not at all: the supervisor takes users once it is there.
    _write(LINKS.with_suffix(".new"), json.dumps({
        "commands": {"device": commands, "gateway": told.commands},
        "screens": {"device": screens, "gateway": told.screens}}))
    LINKS.with_suffix(".new").rename(LINKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
