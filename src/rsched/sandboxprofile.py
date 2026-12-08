"""WHICH util calls deserve more isolation than the Landlock jail — the profile, derived.

D170 phase 2. The operator's ruling: *"Landlock stays the default, a VM is used
for calls with an untrusted-input or model-authored-code profile. The measured cost is
affordable for a few calls per run and is not for all of them."* Phase 1 measured what "a few"
has to mean: a micro-VM boot costs **+392 ms** over the jail's 61.8 ms (453.9 ms vs 61.8 ms
median) and holds **179 MB** per concurrent call, so the selected set has to be small or the
cost lands on every run.

This module is the SELECTION and the per-call DECISION — and still no launch: nothing here
starts a guest, and how an unselected call is composed does not change by a byte. It exists
ahead of the isolation path deliberately — the set it picks is measurable from the live call
stream today (readmodels/util_stats renders it per util beside that util's real call counts),
so the cost of the escalation is arguable before anything is built on it.

THE SEAM (the operator's second ruling: *"Build the seam: the engine selects micro-VM isolation
for untrusted-input / model-authored-code util calls, Landlock stays the default for everything
else"*). `decide` is where the engine takes that choice, and it is taken BEFORE launch so it is
loggable and testable — the property `sandbox.py` claims for every degradation decision it
makes. The choice is three-valued on the server config's own terms (`vm_isolation:` strict ·
permissive · off, mirroring `sandbox:`), it defaults to `off` so no deployment changes posture
by upgrading, and a selected call that cannot get a guest FALLS BACK to the jail carrying the
reason outward rather than silently. What is still not built, and is deliberately not faked
here: the launch itself. `deploy/d170-microvm/` holds the measured prototype of every mechanism
it needs (root-set sharing, the whole result, one call's secret, the 30-share PCI ceiling), and
no code in `src/` imports it yet.

THE CRITERION, and why it is not "the call touches the network". Measured over the live
library and 4,107 `util` calls in the 120 most recently written transcripts:

- `net: outbound` alone is declared by 42 of 56 utils and carries ~60% of all calls — at
  +392 ms that is ~+7.8 s on a median run, which is the "not for all of them" the ruling
  excludes;
- **net AND no credential of any kind** is 10 utils and 204 calls — **1.7 calls per run**,
  ~0.7 s of added latency per run, 179 MB held one call at a time. That is "a few calls per
  run" literally.

WHAT THE SELECTED SET DOES NOT BUY, measured over 145 live transcripts and 5,065 util calls
rather than argued: **413 of 605 selected calls (68%) name a filesystem path in their own
arguments**, five of them on nearly every call (`git` 200/260, `doc` 72/72, `pytest-run`
101/104, `token-count` 5/5, `video-extract` 10/10). An earlier reading of this module claimed
an anonymous fetch-and-parse "acts on bytes it just downloaded rather than on the run's granted
roots", making phase 1's gap 1 — mounting the caller's roots inside a guest — most of the
way void. It is not: gap 1 is the LOAD-BEARING gap for this very set, whose calls are mostly
local work with a network door rather than remote fetches, so an isolation path has to solve
root sharing before anything else; the engine image's own `virtiofsd` is what serves those
roots (docs/sandboxing.md). Only gap 2 is void by construction, because a selected call
declares no credential.

The expensive-to-serve calls and the trusted-counterparty calls do still overlap, which is why
the criterion excludes BOTH kinds of credential — a `secrets:` name and a private session
directory (see `profile_for_needs`): a credentialed util speaks to the operator's own account
over TLS, which is a named counterparty, not untrusted input.

A PROPERTY OF THE CALL, NEVER A FLAG. Nothing here is declared twice and nothing can be
forgotten: `utils_run.util_needs` already resolves `net` and `secrets` TRANSITIVELY across the
`calls:` graph, because the whole call tree runs in one jail and one env. So a util that
declares nothing itself but reaches `web-request` is already resolved as net-opening, and one
that reaches a credentialed sibling is already resolved as credentialed. A new util gets its
profile the moment it declares what it does — which the library already requires of it.

THE OTHER PROFILE IS A CALL SITE, NOT A UTIL. `model-authored-code` is the write_util
selftest: code the model wrote seconds earlier, run for the first time, with no run roots
mounted. It is not derivable from any util's header — the same util source is ordinary library
code one minute later — so it belongs with the dispatch that knows it is a selftest
(`engine/authoring.py`, `web/api_library_utils.py`, both already distinguished by passing
`sandbox.base_policy`). It is named here so the vocabulary is in one place, and asserted
nowhere here.

NOT SELECTED, each with its reason, because an unstated exclusion is one nobody can argue
with: a credentialed net call (named counterparty, and the call the VM cannot serve without
solving secret injection); a net call holding a private SESSION DIRECTORY — `signal` and
`whatsapp` keep a signed-in account in `fs: rw $…_SESSION_DIR`, which is a credential stored as
a file rather than as a `secrets:` name, so the same exclusion applies for the same reasons;
a local call with no network (31% of the stream — the bytes are the
operator's own files and the jail already bounds which are visible); a `script` action (a
routine's own committed helper is not model-authored *in the call*); `shell` (handed no store
secret, runs the operator's own box — wrapping it would select the escape hatch and nothing
else).
"""

from __future__ import annotations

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
#: `off` is the default: the escalation exists in the engine before any guest is launched by it,
#: which is the order of work the ruling asks for (the selection is measurable first).
VM_MODES = ("strict", "permissive", "off")


class VmUnavailableError(Exception):
    """The micro-VM path was SELECTED for this call and cannot engage.

    Raised only under `vm_isolation: strict`, where the operator asked for the hard guarantee
    and a refusal is the honest answer. Under `permissive` the same condition is a FALLBACK —
    see `decide`, which never raises.
    """


def vm_available(*, which=None, kvm=Path("/dev/kvm")) -> str:
    """"" when a guest could be launched on this host, else WHY it could not, in one phrase.

    Three things, each probed rather than assumed, because every one of them has been absent on
    this box at some point: the hypervisor, the filesystem daemon that shares a root into the
    guest, and `/dev/kvm` itself (present but ungrantable inside a container that holds no
    capabilities). The phrase is for the operator, so it names the missing thing.
    """
    finder = which or shutil.which
    for binary in ("cloud-hypervisor", "virtiofsd"):
        if not finder(binary):
            return f"{binary} is not installed on this host"
    if not Path(kvm).exists():
        return f"{kvm} is absent — this host exposes no hardware virtualization"
    return ""


def decide(profile: str | None, *, mode: str, unavailable: str | None = None) -> dict:
    """WHICH isolation one call gets, decided HERE and before launch — never during it.

    `sandbox.py`'s own contract is that *"every degradation decision is taken HERE, before
    launch, so it is loggable and testable"*, and this is that decision for the escalation: a
    dict carrying the isolation chosen, the profile that chose it, and — when the choice is not
    the one the profile asked for — the REASON, so a fallback is a fact the run records rather
    than a silence. An UNSELECTED call always gets `JAIL` with no reason: it composes exactly as
    it does today, which is the whole point of a selector.

    `unavailable` is `vm_available()`'s phrase, passed in rather than probed here so a caller
    can decide once per process instead of once per call.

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
