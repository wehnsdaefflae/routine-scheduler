"""What the JAIL decided about a call's paths, as the fields its observation carries.

Six jail decisions are invisible from inside the command: an unstat-able granted root is
dropped, run dirs beyond the run-history depth are never mounted, a write root that holds run
directories is mounted entry by entry, a path outside every mounted root fails with a bare
`Permission denied`, so does one in the host's `/tmp`, which a run's commands do not have, and
a call that declared no outbound network is refused every connection
with that same `Permission denied`. Landlock gives no diagnostics, so a jail denial reads
exactly like a file-permission error — or, for the network, like a host that will not answer;
the same `SandboxPolicy` the jail was composed from is asked here, and its answer rides the
call's observation. The network is the one decision the policy does not carry, because it is
the CALLABLE's own declaration: the caller passes the flag it composed the jail with, and a
caller that cannot say passes nothing and is told nothing.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.core import scratch
from rsched.permissions import rundepth

from . import grantroots, landlock, rootseal, sandbox
from .machine import client as machineclient

#: An absolute path as a command's own diagnostics print one — quoted, bare, or trailing a
#: colon. Deliberately crude: a candidate is kept only when it exists on disk, so a
#: mis-captured fragment drops out on its own.
_PATH = re.compile(r"/[^\s'\"<>:,)]+")

#: How many to name: the first few distinct paths are the diagnosis.
MAX_BLOCKED = 4

BLOCKED_NOTE = (
    "these paths exist on the host but are OUTSIDE this call's filesystem jail, so the kernel "
    "refused them — the error you see is a jail denial, not a missing or mis-typed file. A "
    "util, script or shell command sees only the routine's own dir, its unsealed children and "
    "the fs roots this routine was granted. Ask for the root with a deferred ask_user, or work "
    "on a copy inside your working directory.")

DEAD_ROOTS_NOTE = (
    "the kernel cannot stat these granted fs roots (a dead or flaky mount). A READ root is "
    "dropped from this call's jail so the rest of your tools keep working — a util needing it "
    "fails on its own merits; a WRITE root refuses the call instead, because a write under it "
    "would land nowhere. Repair the mount or ask for the root to be removed from this "
    "routine's config.")


CARVED_NOTE = (
    "these write roots hold routine or conversation directories, so nothing can be created, "
    "renamed or removed directly in them or at the top level of such a directory. Write the "
    "existing file in place, or use the file actions (write_file, edit_file, delete, move).")

SCRATCH_NOTE = (
    "the host's /tmp and /var/tmp are closed to a run's commands, so the kernel refused this "
    "path — nothing is wrong with the file or its permissions. Temporary files belong in this "
    "run's scratch folder, which the command has as $TMPDIR: name it where you named /tmp, and "
    "in a script of your own read it from the environment instead of writing the path out.")

MACHINE_NOTE = (
    "this command ran in the routine's virtual machine, where no login of the host is present "
    "unless the util's `fs:` line names it and this routine was granted it. If the command needs "
    "a login, ask for that grant or use a declared secret instead of signing in there.")

EFFECTS_UNKNOWN_NOTE = (
    "the virtual machine was lost while this command was running there, so WHAT IT DID is "
    "unknown: it may have finished, finished partly, or not started. Do not simply run it "
    "again — find out what it changed first, and only then decide.")

NET_DENIED_NOTE = (
    "this call declared NO outbound network, so the kernel refused its connection — the "
    "`Permission denied` you see is the jail, not a credential, a firewall or a host that is "
    "down. A util or script reaches the network only when its module DOCSTRING carries a "
    "`net: outbound` line (and the library only through `calls:`); add that line and rerun. A "
    "call that must stay offline should not be reaching out at all.")

#: What a failing call prints when the kernel refused its CONNECTION rather than a path. The
#: name of a networking caller, or a connect/resolve the error names in words: a denied path
#: carries neither, which is the whole distinction between the two EACCES.
_NET_CALL = re.compile(
    r"urlopen|URLError|HTTPSConnectionPool|HTTPConnectionPool|ConnectionError|NewConnectionError|"
    r"gaierror|ClientConnectorError|\bconnect(?:ion|ing)?\b|getaddrinfo|"
    r"\bsocket\b|\bTCP\b|\bDNS\b", re.IGNORECASE)

#: What a tool prints when it has no login.
_NO_LOGIN = re.compile(r"not logged in|log ?in required|please (log|sign) ?in|unauthenticated|"
                       r"authentication (failed|required)|gh auth login|\b401\b", re.IGNORECASE)

#: What a tool prints when the kernel refused it.
_DENIED = re.compile(r"permission denied|\bEACCES\b", re.IGNORECASE)


def closed_tmp(policy: sandbox.SandboxPolicy, output: str) -> list[str]:
    """The paths under the host's temporary folders that `output` names beside a permission
    error, at most `MAX_BLOCKED` — none for a command that has those folders: one in the virtual
    machine, and one with no run's scratch in force. Unlike `blocked_paths` the path need not
    exist: what a command was refused there is mostly the file it meant to create.
    """
    said = str(output or "")
    if policy.in_machine() or scratch.current() is None or not _DENIED.search(said):
        return []
    closed = [p for p in dict.fromkeys(_PATH.findall(said))
              if any(p == root or p.startswith(f"{root}/") for root in sandbox.HOST_TMP)
              and p not in sandbox.HOST_LOCKS]
    return closed[:MAX_BLOCKED]


def carved_roots(policy: sandbox.SandboxPolicy, output: str) -> list[str]:
    """The write roots mounted entry by entry, when `output` reports a permission error. Total,
    like `blocked_paths`.
    """
    if not _DENIED.search(str(output or "")):
        return []
    try:
        return rootseal.carved_roots(policy)
    except (OSError, RuntimeError):
        return []


def net_denied(output: str, *, net: bool | None) -> bool:
    """Did the jail refuse this FAILED call's network? `net` is the flag the jail was composed
    with — None from a caller that cannot say, which is never diagnosed.

    Two conditions, because a denied path and a denied connect are the same EACCES: the call
    declared no egress, and its own diagnostics name a connection rather than a file.
    """
    if net is not False:
        return False
    said = str(output or "")
    return bool(_DENIED.search(said) and _NET_CALL.search(said))


def blocked_paths(policy: sandbox.SandboxPolicy, output: str, *,
                  engine_api: bool = False) -> list[str]:
    """The absolute paths `output` names that EXIST on the host and no mounted root covers, at
    most `MAX_BLOCKED`. Existence is what separates a jail denial from a typo: a path that is
    not there is a missing file whatever the jail says.

    Total: any trouble composing the root list answers `[]`, because a diagnostic may never be
    the reason a call's observation fails to render.
    """
    try:
        roots = [Path(p).resolve() for p in sandbox.mounted_roots(policy, engine_api=engine_api)]
    except Exception:
        return []
    out: list[str] = []
    for raw in dict.fromkeys(_PATH.findall(str(output or ""))):
        if len(out) >= MAX_BLOCKED:
            break
        try:
            path = Path(raw)
            if not path.exists():
                continue                      # a missing file is a missing file, not a jail
            resolved = path.resolve()
            if not any(resolved == r or resolved.is_relative_to(r) for r in roots):
                out.append(str(path))
        except (OSError, ValueError):
            continue
    return out


def jail_notes(policy: sandbox.SandboxPolicy, out: str = "", err: str = "",
               code: int = 0, *, engine_api: bool = False, net: bool | None = None) -> dict:
    """The observation fields for one jailed call — `{}` when the jail withheld nothing.
    `run_depth` names the refused run dirs and the depth; `dead_fs_roots` the unstat-able
    roots; `blocked_paths` the paths a FAILED call named that the jail does not contain;
    `closed_tmp` those of them under the host's temporary folders, with the run's scratch folder;
    `net_denied` that a FAILED call's connection was refused because it declared no egress;
    `jail_refused`, alone, why the jail did not run the command at all;
    `carved_roots` the write roots whose own level takes no new entry, on a permission error;
    `machine_logins` that a command which missed a login ran in the virtual machine.

    The call's streams and exit code go in, so that whether it FAILED — the condition for
    asking about blocked paths at all — is decided here once and not at each call site. `net`
    is the egress flag the caller composed the jail with; a caller that cannot say (`shell`,
    which always has the network) passes nothing and gets no network note.
    """
    notes = rundepth.note(policy.run_depth, policy.read_roots)
    if dead := grantroots.unreadable_roots(policy):
        notes["dead_fs_roots"] = {"paths": list(dead), "note": DEAD_ROOTS_NOTE}
    closed = closed_tmp(policy, f"{out}\n{err}") if code else []
    if closed:
        notes["closed_tmp"] = {"paths": closed, "scratch": str(scratch.current()),
                               "note": SCRATCH_NOTE}
    if code and (blocked := [p for p in blocked_paths(policy, f"{out}\n{err}",
                                                      engine_api=engine_api)
                             if p not in closed]):
        notes["blocked_paths"] = {"paths": blocked, "note": BLOCKED_NOTE}
    if code and net_denied(f"{out}\n{err}", net=net):
        notes["net_denied"] = {"note": NET_DENIED_NOTE}
    if refused := landlock.refusal(code, err):
        return {"jail_refused": refused}
    if code and (carved := carved_roots(policy, f"{out}\n{err}")):
        notes["carved_roots"] = {"paths": carved, "note": CARVED_NOTE}
    if code == machineclient.EXIT_EFFECTS_UNKNOWN:
        notes["machine_effects_unknown"] = {"note": EFFECTS_UNKNOWN_NOTE}
        return notes
    if code and policy.in_machine() and _NO_LOGIN.search(f"{out}\n{err}"):
        notes["machine_logins"] = {"note": MACHINE_NOTE}
    return notes
