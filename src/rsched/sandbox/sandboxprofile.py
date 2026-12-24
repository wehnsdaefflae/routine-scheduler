"""WHICH util calls get more isolation than the Landlock jail, and the per-call DECISION.

The jail is the default. A micro-VM (`microvm`) is for two profiles: UNTRUSTED INPUT — a call
that opens the network and carries no credential of any kind, read off its resolved
`UtilNeeds` — and MODEL-AUTHORED CODE, which is a call site and not a header (the selftest of
a util just written). The decision is taken before launch on the server's `vm_isolation:`
(strict · permissive · off, as `sandbox:`): a selected call that cannot get a guest falls back
to the jail with its reason carried outward, and is refused only under `strict`.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from rsched.utils.calltree import UtilNeeds

#: The profile of a call whose INPUT comes from an unnamed counterparty: it opens the network
#: and carries no credential, so there is nobody on the other end the operator chose.
UNTRUSTED_INPUT = "untrusted-input"
#: The profile of a call RUNNING CODE THE MODEL JUST WROTE. Owned by the dispatch that knows a
#: call is a selftest; no util header can say it.
MODEL_AUTHORED_CODE = "model-authored-code"

#: The isolation a call is composed with: the Landlock jail, or the one escalation above it.
JAIL = "jail"
MICROVM = "microvm"

#: The server-config `vm_isolation:` values — the same trichotomy as `sandbox:`.
VM_MODES = ("strict", "permissive", "off")


class VmUnavailableError(Exception):
    """A micro-VM was SELECTED for this call and cannot engage. Raised only under
    `vm_isolation: strict`; under `permissive` the same condition is a fallback.
    """


#: Where the image build puts the guest kernel and initramfs (deploy/microvm/build-guest.sh).
GUEST_DIR = Path("/opt/rsched-vm")
#: The guest network links the container entrypoint makes (deploy/microvm/net-setup.sh): taps
#: owned by the engine's user, one /30 each, so a guest's NIC needs no privilege.
TAP_PREFIX = "rsvm"
NET_DIR = Path("/sys/class/net")
#: Shares one guest can hold: a 32-slot PCI bus less the host bridge, the entropy device and
#: the NIC.
SHARE_CEILING = 29


def taps(net_dir: Path = NET_DIR) -> list[str]:
    """The guest links on this host, in slot order."""
    if not net_dir.is_dir():
        return []
    names = [p.name for p in net_dir.iterdir()
             if p.name.startswith(TAP_PREFIX) and p.name[len(TAP_PREFIX):].isdigit()]
    return sorted(names, key=lambda n: int(n[len(TAP_PREFIX):]))


def vm_available(*, which=None, kvm=Path("/dev/kvm"), guest=GUEST_DIR, net_dir=NET_DIR) -> str:
    """"" when a guest could be launched on this host, else WHY it could not, in one phrase
    naming the missing part: the hypervisor, the filesystem daemon, `/dev/kvm` and the right to
    open it, the guest image, or the tap links a guest's network rides. Each is probed.
    """
    finder = which or shutil.which
    for binary in ("cloud-hypervisor", "virtiofsd"):
        if not finder(binary):
            return f"{binary} is not installed on this host"
    if not Path(kvm).exists():
        return f"{kvm} is absent — this host exposes no hardware virtualization"
    if not os.access(kvm, os.R_OK | os.W_OK):
        return f"{kvm} is present but this user cannot open it"
    for part in ("vmlinuz", "initramfs.cpio.gz"):
        if not (Path(guest) / part).is_file():
            return f"the guest image has no {part} under {guest}"
    if not taps(Path(net_dir)):
        return (f"no guest network links ({TAP_PREFIX}<n>) exist — the container was started "
                f"without NET_ADMIN and /dev/net/tun")
    return ""


def decide(profile: str | None, *, mode: str, unavailable: str | None = None) -> dict:
    """WHICH isolation one call gets, as `{isolation, profile, fell_back}` — a pure function of
    its arguments, so the decision is loggable and testable before anything launches.
    `unavailable` is `vm_available()`'s phrase; `fell_back` carries it when the jail stands in.

    An unselected call always gets the jail with no reason. A selected call that cannot get a
    guest FALLS BACK to the jail and carries the reason: refusing it would turn an escalation
    above the jail into an outage, while a silent fallback would leave an operator believing a
    class of calls is VM-isolated when it is not. Only `strict` raises `VmUnavailableError`.
    """
    if mode not in VM_MODES:
        mode = "off"
    if not profile or mode == "off":
        return {"isolation": JAIL, "profile": profile, "fell_back": None}
    if unavailable:
        if mode == "strict":
            raise VmUnavailableError(
                f"the call's profile is {profile!r} and vm_isolation is 'strict', but "
                f"{unavailable} — the util will not run")
        return {"isolation": JAIL, "profile": profile, "fell_back": unavailable}
    return {"isolation": MICROVM, "profile": profile, "fell_back": None}


def effective(profile: str | None, *, mode: str) -> dict:
    """What a call of `profile` ACTUALLY gets on this host right now, probed once — the answer
    to "is the escalation I configured in force?", for a reading to report: `{mode, in_force,
    isolation, fell_back}`, where `isolation` is `microvm`, `jail` or `refused`.
    """
    unavailable = vm_available()
    mode = mode if mode in VM_MODES else "off"
    # Derived from `decide`, never re-decided: a second copy of the question is how a reading
    # comes to disagree with the launch path it describes.
    try:
        decided = decide(profile, mode=mode, unavailable=unavailable)
    except VmUnavailableError as exc:
        return {"mode": mode, "in_force": False, "isolation": "refused",
                "fell_back": str(exc)}
    return {"mode": mode, "in_force": decided["isolation"] == MICROVM,
            "isolation": decided["isolation"], "fell_back": decided["fell_back"]}


def profile_for_needs(needs: UtilNeeds) -> str | None:
    """The isolation profile of a call to a util declaring `needs`, or None for the jail.

    A credential is not always an environment variable: a util declaring a private path of its
    own (`fs: rw $…_SESSION_DIR`) keeps a signed-in account there as a file. Such a call speaks
    to a counterparty the operator chose, exactly as one with a declared secret does, and a
    guest could not serve it without mounting the store — so neither is selected.
    """
    if not needs.net:
        return None
    if needs.secrets or needs.fs_paths:
        return None
    return UNTRUSTED_INPUT
