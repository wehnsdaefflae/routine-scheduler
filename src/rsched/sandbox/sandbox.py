"""The jail a command runs in: one caller's `SandboxPolicy`, and `wrap`, which composes it.

A jailed command sees the fixed toolchain it needs to execute at all, the util library
read-only, the routine's own directory as `ownseal` carves it, and those of the run's granted
roots the callable declares it needs. A declaration narrows what the run holds and never widens
it. The server's `sandbox:` mode decides what happens when the kernel cannot enforce that:
`strict` refuses the call, `permissive` warns once and runs it bare, `off` never wraps. Every
such decision is taken HERE, before launch; the child wrapper (`landlock.py`) is always strict.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.core.paths import expand, within
from rsched.permissions import fsroots, rundepth
from rsched.utils import catalog

from . import landlock, ownseal

if TYPE_CHECKING:
    from rsched.config.server import ServerConfig

log = logging.getLogger("rsched.sandbox.sandbox")

#: System trees every command needs to execute at all: interpreters, libraries, certificates and
#: DNS, `/proc` and `/sys`, host service logs. The daemon user's HOME is deliberately absent, so
#: the secrets store, `~/.credentials` and `~/.ssh` stay invisible.
SYSTEM_RO = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc", "/opt",
             "/run", "/sys", "/proc", "/var/log")
SYSTEM_RW = ("/tmp", "/var/tmp", "/dev")  # noqa: S108 — jail roots, not temp-file handling
#: HOME-scoped toolchain, read-only: launchers, the git and gh identity a util pushes with, and
#: the host `claude` CLI install.
HOME_RO = (".local/bin", ".local/share/claude", ".gitconfig", ".config/git", ".config/gh")
#: HOME-scoped tool state, read-write: uv's environments and managed Pythons, the XDG cache and
#: state dirs, the `claude` CLI's session state.
HOME_RW = (".cache", ".local/share/uv", ".local/state", ".claude", ".claude.json")

#: Operator-staged asset dirs under the routines home that every run may READ whatever the
#: routine was granted — host resources no single routine owns.
_SHARED_RO_UNDER_ROUTINES = (".control/nopecha-extension",)


class SandboxRefusal(Exception):  # noqa: N818 — a refusal decision, not an error condition
    """The jail cannot be composed as specified and the call must not run — the caller turns
    this into the call's error observation.
    """


@dataclass(frozen=True)
class SandboxPolicy:
    """One caller's jail inputs: the server's modes and the RUN-derived filesystem roots.

    `read_roots` and `write_roots` are grants, seen only by a callable that declares them.
    `own_dir` is no grant and is still narrowed: `recipe_unlocked` lifts the recipe's write seal,
    and `run_depth` says which previous run directories stay readable — None for a policy with
    no run behind it, which falls to the closed default (`ownseal.mount_own_dir`).
    """

    mode: str = "permissive"
    read_roots: tuple[Path, ...] = ()
    write_roots: tuple[Path, ...] = ()
    own_dir: Path | None = None
    recipe_unlocked: bool = False
    run_depth: rundepth.Scope | None = None
    #: The server's `vm_isolation:` — whether a call `sandboxprofile` selects boots a guest.
    vm_isolation: str = "off"


def shared_read_roots(server) -> tuple[Path, ...]:
    """The operator-staged asset dirs that exist under `server`'s routines home — none for a
    server object that carries no routines home.
    """
    home = getattr(server, "routines_home", None)
    if home is None:
        return ()
    return tuple(p for rel in _SHARED_RO_UNDER_ROUTINES
                 if (p := Path(home) / rel).exists())


def policy_for_ctx(ctx) -> SandboxPolicy:
    """The policy of one LIVE run: its effective fs roots (config roots plus the run's one-time
    grants — the set its own file actions honour), the shared asset dirs, its routine dir and
    its run-history depth. One source, two enforcers: the action gates read the same grants.
    """
    return SandboxPolicy(mode=ctx.server.sandbox,
                         read_roots=(*ctx.read_roots(), *shared_read_roots(ctx.server)),
                         write_roots=tuple(ctx.write_roots()),
                         own_dir=ctx.routine.dir,
                         recipe_unlocked=ownseal.recipe_unlocked_for(ctx),
                         run_depth=rundepth.scope_for_ctx(ctx),
                         vm_isolation=ctx.server.vm_isolation)


def base_policy(server: ServerConfig) -> SandboxPolicy:
    """The run-less policy (a util selftest, a daemon-side util call): the toolchain and the
    util library only — no routine roots.
    """
    return SandboxPolicy(mode=server.sandbox, vm_isolation=server.vm_isolation)


def available() -> bool:
    """Can the jail engage at all on this kernel (filesystem rules, ABI ≥ 1)?"""
    return landlock.abi_version() >= 1


def toolchain() -> tuple[list[str], list[str]]:
    """`(read-only, read-write)` host paths every jailed command gets, this interpreter's own
    prefixes and `uv`'s directory among them.
    """
    home = Path.home()
    ro = [*SYSTEM_RO, sys.prefix, sys.base_prefix,
          *(str(home / rel) for rel in HOME_RO)]
    if uv := shutil.which("uv"):
        ro.append(str(Path(uv).resolve().parent))
    rw = [*SYSTEM_RW, tempfile.gettempdir(), *(str(home / rel) for rel in HOME_RW)]
    return ro, rw


def mounted_roots(policy: SandboxPolicy) -> list[str]:
    """Every host path a command under `policy` can reach: the toolchain, the routine's own dir
    and the granted roots.

    Deliberately WIDER than the real ruleset and never narrower (the own dir is carved child by
    child, a private store admitted per util): its one consumer is a diagnostic that says "this
    path is outside your jail", which may stay silent about a path but must never wrongly accuse
    the jail of blocking one.
    """
    ro, rw = toolchain()
    roots = [*ro, *rw]
    if policy.own_dir is not None:
        roots.append(str(policy.own_dir))
    return [*roots, *(str(p) for p in (*policy.read_roots, *policy.write_roots))]


@lru_cache(maxsize=8)
def _private_stores(libraries_home: str, stamp: float) -> frozenset[Path]:  # noqa: ARG001 — `stamp` is the cache key: a util revision changes it and the scan reruns
    out: set[Path] = set()
    try:
        for util in catalog.list_utils(Path(libraries_home)):
            for _mode, declared in util.get("fs_paths") or ():
                expanded = os.path.expandvars(declared)
                if "$" not in expanded:      # an unset variable names no path to subtract
                    out.add(expand(expanded))
    except OSError:
        return frozenset()
    return frozenset(out)


def private_store_paths(libraries_home: Path) -> frozenset[Path]:
    """Every path some util's `fs:` line claims as a PRIVATE store, across the whole library —
    the same answer for every run, cached on the newest util directory's mtime.
    """
    root = Path(libraries_home) / "utils"
    try:
        stamp = max((d.stat().st_mtime for d in root.iterdir() if d.is_dir()), default=0.0)
    except OSError:
        return frozenset()
    return _private_stores(str(libraries_home), stamp)


_warned: set[str] = set()


def _warn_once(key: str, message: str) -> None:
    if key not in _warned:
        _warned.add(key)
        log.warning("%s", message)


def _unreadable(root: Path | str) -> bool:
    """True when the kernel cannot stat this granted root at all — a half-dead mount. THE ONE
    probe every root touch in `wrap` asks. A path that merely does not exist is not unreadable:
    a missing write root is created and a missing read root warned about.
    """
    try:
        Path(root).stat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def unreadable_roots(policy: SandboxPolicy) -> tuple[str, ...]:
    """The granted roots of `policy` the kernel cannot stat, read and write alike — for the
    observation the RUN reads, which `wrap`'s log line never reaches.
    """
    return tuple(str(root) for root in (*policy.read_roots, *policy.write_roots)
                 if _unreadable(root))


def _drop_unreadable_read_roots(policy: SandboxPolicy) -> SandboxPolicy:
    """The policy without the READ roots the kernel cannot stat, each one named in the log.
    Degrade, do not abort: a util that needed the dead root then fails on its own merits,
    instead of every util in the run failing on a root it never opens.
    """
    kept, dropped = [], []
    for root in policy.read_roots:
        if _unreadable(root):
            dropped.append(root)
            _warn_once(f"eio:{root}", f"granted read root {root} cannot be read "
                                      f"(the kernel cannot stat it — a dead or flaky mount): "
                                      f"dropped from the util jail for this call, so the rest "
                                      f"of the run's tools keep working")
            continue
        kept.append(root)
    if not dropped:
        return policy
    return replace(policy, read_roots=tuple(kept))


def _refuse_unreadable_write_roots(policy: SandboxPolicy) -> None:
    """Raise `SandboxRefusal` naming any WRITE root the kernel cannot stat. Asymmetric with the
    read side on purpose: a dropped read is a loss the run can discover, a dropped write lands
    nowhere it was meant to.
    """
    dead = [str(root) for root in policy.write_roots if _unreadable(root)]
    if dead:
        raise SandboxRefusal(
            f"granted write root(s) {', '.join(dead)} cannot be read (the kernel cannot stat "
            f"them — a dead or flaky mount), so the jail cannot grant the write they exist for. "
            f"A write root is not degraded the way a read root is: a write under it would land "
            f"nowhere it was meant to. Remove the root from this routine's fs_write_roots, or "
            f"repair the mount.")


def _ensure_write_roots(policy: SandboxPolicy) -> None:
    """Create the granted write roots that do not exist yet. The child wrapper skips a path it
    cannot open, so a missing root would be dropped silently and the grant surface as a
    permission error on first use: the grant implies the directory. Read roots are NOT created
    (that would mask a config typo) — a missing one is warned about, once per path.
    """
    for root in [*policy.write_roots, *([policy.own_dir] if policy.own_dir else [])]:
        try:
            Path(root).mkdir(parents=True, exist_ok=True)
        except OSError as exc:   # e.g. the root is actually a file, or a parent is read-only
            _warn_once(f"wr:{root}", f"cannot create granted write root {root}: {exc}")
    for root in policy.read_roots:
        if not Path(root).exists():
            _warn_once(f"ro:{root}", f"granted read root {root} does not exist — "
                                     f"it grants nothing until created")


def _without_planted_links(policy: SandboxPolicy) -> SandboxPolicy:
    """The policy without the granted roots that reach a credential store only THROUGH A
    SYMLINK. A grant is checked as the root is when granted; the jail opens it as it is NOW, and
    Landlock follows a link planted since. A root naming a store OPENLY is kept: the config
    loader reports it and keeps it on purpose.
    """
    def keep(roots: tuple[Path, ...]) -> tuple[Path, ...]:
        kept = []
        for root in roots:
            if fsroots.reaches_store_only_through_a_link(root):
                _warn_once(f"guarded:{root}", f"dropped granted root {root} from the util "
                                              "jail: it is a symlink into a credential store "
                                              "— the config dir, ~/.credentials or ~/.ssh")
                continue
            kept.append(root)
        return tuple(kept)

    return replace(policy, read_roots=keep(policy.read_roots),
                   write_roots=keep(policy.write_roots))


def _admit(declared: str, granted: tuple[Path, ...]) -> Path | None:
    """A declared private path, resolved, when a granted root equals or contains it; else None.

    `$VAR` expands from the DAEMON's environment, never the run's — a run that could set the
    variable could aim the mount. Containment is judged on the RESOLVED path, as Landlock
    mounts it: `<granted>/../secret` and a symlink out of the root are lexically under the
    grant and open a path that is not.
    """
    expanded = os.path.expandvars(declared)
    if "$" in expanded:
        return None          # the variable is not set daemon-side: it names no path at all
    resolved = expand(expanded).resolve()
    for root in granted:
        if within(root, resolved):
            return resolved
    return None


def wrap(cmd: list[str], *, policy: SandboxPolicy, libraries_home: Path,
         net: bool, fs_roots: bool, fs_paths: tuple[tuple[str, str], ...]) -> list[str]:
    """The command that actually runs: `cmd` behind the `landlock.py` child wrapper when the
    jail engages, `cmd` itself when the mode says (or allows) running bare. Raises
    `SandboxRefusal` when it must not run at all.

    `fs_roots` and `fs_paths` are the callable's declaration of which granted roots it needs:
    `fs_roots` takes them wholesale (a util acting on caller-supplied paths, every script and
    shell command); `fs_paths` names `(mode, path)` private stores mounted for the declarer
    alone. `net=False` denies all TCP.
    """
    # An unstat-able root is decided first, so no later step raises on it or misreads it as a
    # planted link; links go before anything creates a directory through one.
    _refuse_unreadable_write_roots(policy)
    policy = _drop_unreadable_read_roots(policy)
    policy = _without_planted_links(policy)
    _ensure_write_roots(policy)   # mode-independent: the grant implies the directory
    if policy.mode == "off":
        return list(cmd)
    strict = policy.mode == "strict"
    if not available():
        msg = ("the util sandbox cannot engage: Landlock is unavailable "
               "(kernel < 5.13, LSM not enabled, or seccomp blocks it)")
        if strict:
            raise SandboxRefusal(
                f"{msg} — sandbox mode is 'strict', so utils will not run unsandboxed; "
                f"set `sandbox: permissive` (or off) in config.yaml, or enable Landlock")
        _warn_once("unavailable", f"{msg} — sandbox mode 'permissive': utils run UNSANDBOXED")
        return list(cmd)
    if not net and landlock.abi_version() < landlock.NET_ABI:
        msg = (f"this util declares net: none, but TCP denial needs Landlock ABI "
               f"{landlock.NET_ABI} (kernel has {landlock.abi_version()})")
        if strict:
            raise SandboxRefusal(f"{msg} — sandbox mode is 'strict', so the util will not run")
        _warn_once("net", f"{msg} — sandbox mode 'permissive': filesystem jail only")
        net = True
    ro, rw = toolchain()
    ro.append(str(libraries_home))
    ls: list[str] = []
    ownseal.mount_own_dir(policy, ro, rw, ls)
    if fs_roots:
        # The granted roots wholesale, MINUS every path some util claims as a private store:
        # a claim is a statement about the PATH, so it binds every util that did not make it.
        # Compared resolved on both sides, as `_admit` and Landlock do.
        private = {q.resolve() for q in private_store_paths(libraries_home)}
        ro += [str(p) for p in policy.read_roots if Path(p).resolve() not in private]
        rw += [str(p) for p in policy.write_roots if Path(p).resolve() not in private]
    # The declarer's own stores are re-admitted, each against the grant that covers it; a write
    # grant carries read.
    for mode, declared in fs_paths:
        if (p := _admit(declared, policy.write_roots)) is not None:
            (rw if mode == "rw" else ro).append(str(p))
        elif mode == "ro" and (p := _admit(declared, policy.read_roots)) is not None:
            ro.append(str(p))
    # Rights are additive downward, so a granted root that IS the routine dir would re-grant
    # read beneath everything `mount_own_dir` just carved: it is dropped from the wholesale
    # mount. A root ABOVE the routine dir cannot be carved and is reported to the run instead
    # (`rundepth.uncarvable`).
    if policy.own_dir is not None:
        own = Path(policy.own_dir).resolve()
        ro = [p for p in ro if Path(p).resolve() != own]
    spec = {"ro": sorted(set(ro)), "rw": sorted(set(rw)),
            "ls": sorted(set(ls)), "net": bool(net)}
    wrapper = str(Path(landlock.__file__).resolve())
    return [sys.executable, wrapper, json.dumps(spec, separators=(",", ":")), "--", *cmd]
