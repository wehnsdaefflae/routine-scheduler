"""WHICH util calls deserve more isolation than the Landlock jail, and the per-call DECISION.

D170: the jail stays the default; a micro-VM (`microvm.py`) is for calls with an
UNTRUSTED-INPUT or MODEL-AUTHORED-CODE profile — affordable for a few calls per run, not for all
of them (docs/sandboxing.md § Which calls deserve MORE than the jail holds the measurements).

THE CRITERION is a property of the call, never a flag: net AND no credential of any kind,
read from the `UtilNeeds` `utils_run.util_needs` already resolves transitively over `calls:`. A
credentialed call speaks to a counterparty the operator chose — a `secrets:` name, or a private
session directory (`fs: rw $…_SESSION_DIR`), which is a signed-in account stored as a file. A
local call with no network, a routine's own `script` and `shell` are not selected either.
`model-authored-code` is a CALL SITE, not a header: the write_util selftest, which
`utils_run.selftest` marks.

THE DECISION is taken before launch so it is loggable and testable (`decide`), on the server's
`vm_isolation:` (strict · permissive · off, mirroring `sandbox:`; `off` by default so upgrading
changes no deployment's posture). A selected call that cannot get a guest FALLS BACK to the jail
with its reason carried outward — refused only under `strict`.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

#: The profile of a call whose INPUT comes from an unnamed counterparty: it opens the network
#: and carries no credential, so there is nobody on the other end the operator chose.
UNTRUSTED_INPUT = "untrusted-input"

#: The profile of a call RUNNING CODE THE MODEL JUST WROTE (the write_util selftest). Not
#: derivable from a util header — see the module docstring; the dispatch that knows a call is
#: a selftest owns it.
MODEL_AUTHORED_CODE = "model-authored-code"


#: The isolation a call is composed with. `JAIL` is today's Landlock jail and the answer for
#: ~95% of the live call stream; `MICROVM` is the one authorized escalation above it.
JAIL = "jail"
MICROVM = "microvm"

#: The server-config `vm_isolation:` values, deliberately the SAME trichotomy as `sandbox:`
#: (strict · permissive · off) so an operator who already understands one understands this one.
VM_MODES = ("strict", "permissive", "off")


class VmUnavailableError(Exception):
    """The micro-VM path was SELECTED for this call and cannot engage.

    Raised only under `vm_isolation: strict`, where the operator asked for the hard guarantee
    and a refusal is the honest answer. Under `permissive` the same condition is a FALLBACK —
    see `decide`, which never raises.
    """


#: Where the image build puts the guest kernel and initramfs (deploy/microvm/build-guest.sh).
GUEST_DIR = Path("/opt/rsched-vm")
#: The guest network links the container entrypoint makes (deploy/microvm/net-setup.sh): taps
#: owned by the engine's user, one /30 each, so a guest's NIC needs no privilege.
TAP_PREFIX = "rsvm"
NET_DIR = Path("/sys/class/net")
#: Shares one guest can hold: a 32-slot PCI bus less the host bridge, the entropy device and
#: the NIC (30 measured without a NIC — deploy/microvm's record in docs/sandboxing.md).
SHARE_CEILING = 29


def taps(net_dir: Path = NET_DIR) -> list[str]:
    """The guest links on this host, in slot order."""
    if not net_dir.is_dir():
        return []
    names = [p.name for p in net_dir.iterdir()
             if p.name.startswith(TAP_PREFIX) and p.name[len(TAP_PREFIX):].isdigit()]
    return sorted(names, key=lambda n: int(n[len(TAP_PREFIX):]))


def vm_available(*, which=None, kvm=Path("/dev/kvm"), guest=GUEST_DIR, net_dir=NET_DIR) -> str:
    """"" when a guest could be launched on this host, else WHY it could not, in one phrase.

    Each part is probed rather than assumed, because every one of them has been absent on this
    box at some point: the hypervisor, the filesystem daemon, `/dev/kvm` and the right to open
    it (a device mapped in with the host's group id names nothing in the container), the guest
    image, and the tap links a guest's network rides. The phrase names the missing thing.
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
    """WHICH isolation one call gets, decided HERE and before launch — never during it.

    `sandbox.py`'s own contract is that *"every degradation decision is taken HERE, before
    launch, so it is loggable and testable"*, and this is that decision for the escalation: a
    dict carrying the isolation chosen, the profile that chose it, and — when the choice is not
    the one the profile asked for — the REASON, so a fallback is a fact the run records rather
    than a silence. An UNSELECTED call always gets `JAIL` with no reason: it composes exactly as
    it does today, which is the whole point of a selector.

    `unavailable` is `vm_available()`'s phrase, passed in so this stays a pure function of
    its arguments.

    THE FALLBACK IS THE DEFAULT AND IT IS NOT SILENT. Refusing a selected call when no guest
    can start would turn an escalation ABOVE the jail into an outage of the utils that carry
    `websearch` and `pytest-run` — and their protection today IS the jail, so falling back to it
    restores exactly today's posture rather than an unprotected one. But an operator who
    believes a class of calls is VM-isolated while it has quietly been jailed for weeks is worse
    off than one who never selected it, so the fallback carries its reason outward. Only
    `strict` refuses, for the same reason `sandbox: strict` does: it was asked for.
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
    """What the selected set ACTUALLY gets on THIS host right now, for a reading to report.

    `decide` answers for one call with an availability phrase handed to it; this answers the
    operator's question — *is the escalation I configured in force?* — by probing the host once
    and saying which of the three outcomes a selected call meets: `microvm` (it engages),
    `jail` with a `fell_back` phrase (it cannot, and the jail is carrying it), or `refused`
    under `strict`. Without this, a reading could show a selected SET while every one of its
    calls was quietly jailed — the exact silence `decide`'s fallback reason exists to prevent.
    """
    unavailable = vm_available()
    mode = mode if mode in VM_MODES else "off"
    # The refusal is DERIVED from `decide`, never re-decided here. Asking the same question in
    # two places is how a reading comes to disagree with the launch path it describes: a
    # red-first proof of this seam caught exactly that — neutering `decide`'s strict refusal
    # left this function still reporting `refused`, so the guard could not see the policy move.
    try:
        decided = decide(profile, mode=mode, unavailable=unavailable)
    except VmUnavailableError as exc:
        return {"mode": mode, "in_force": False, "isolation": "refused",
                "fell_back": str(exc)}
    return {"mode": mode, "in_force": decided["isolation"] == MICROVM,
            "isolation": decided["isolation"], "fell_back": decided["fell_back"]}


def profile_for_needs(needs) -> str | None:
    """The isolation profile of a call to a util declaring `needs`, or None for the default.

    `needs` is a `utils_run.UtilNeeds` — already resolved transitively over `calls:`. None
    means "the Landlock jail, exactly as today": that is the answer for 95% of the live call
    stream and the only answer this module gives about an unselected call.

    A CREDENTIAL IS NOT ALWAYS AN ENVIRONMENT VARIABLE. A util that declares a private
    read-write path of its own (`fs: rw $WHATSAPP_SESSION_DIR`) keeps an AUTHENTICATED SESSION
    in that directory: the signed-in account is the credential, and it is a file rather than a
    `secrets:` name. Such a call is the same trusted-counterparty call a declared secret
    identifies — it speaks to the operator's own account — so it is excluded for the same two
    reasons: there is a named counterparty on the other end, and a guest could not serve it
    without mounting the session store, which is secret injection by another route.
    """
    if not getattr(needs, "net", False):
        return None
    if getattr(needs, "secrets", None) or getattr(needs, "fs_paths", None):
        return None
    return UNTRUSTED_INPUT
