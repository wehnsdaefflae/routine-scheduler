"""The start check of the container's AppArmor profile. Mounting needs a right Docker's default
profile withholds, and the operator chose a profile of its own over running without one, so
neither process of the broker starts under anything else.
"""

from __future__ import annotations

from pathlib import Path

PROFILE = "rsched-machine"
_ATTRS = (Path("/proc/self/attr/apparmor/current"), Path("/proc/self/attr/current"))


class ConfinementError(Exception):
    """This process is not confined as it must be; the message says how to put that right."""


def current(attrs: tuple[Path, ...] = _ATTRS) -> str:
    """This process's confinement as the kernel words it, "" when AppArmor says nothing."""
    for attr in attrs:
        try:
            return attr.read_text(encoding="utf-8").strip("\0\n ")
        except OSError:
            continue
    return ""


def require(attrs: tuple[Path, ...] = _ATTRS) -> None:
    """Return only when confined by the machine's profile in enforce mode."""
    found = current(attrs)
    if found == f"{PROFILE} (enforce)":
        return
    raise ConfinementError(
        f"the machine's container must run under the AppArmor profile {PROFILE!r} in enforce mode, "
        f"and runs under {found or 'none (the kernel reports no AppArmor)'!r}. On the HOST, load "
        "it with `sudo install -m 0644 deploy/machine/apparmor/rsched-machine /etc/apparmor.d/ && "
        "sudo apparmor_parser -r /etc/apparmor.d/rsched-machine`, give the service "
        f"`security_opt: [apparmor={PROFILE}]`, and recreate the container. It does not start "
        "unconfined or under Docker's default profile.")
