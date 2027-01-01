"""The jail a command runs in: one caller's `SandboxPolicy`, and `wrap`, which composes it.

A jailed command sees the fixed toolchain it needs to execute at all, the util library
read-only, the routine's own directory as `ownseal` carves it, and those of the run's granted
roots the callable declares it needs. A declaration narrows what the run holds and never widens
it. The server's `sandbox:` mode decides what happens when the kernel cannot enforce that:
`strict` refuses the call, `permissive` warns once and runs it bare, `off` never wraps. Every
such decision is taken HERE, before launch; the child wrapper (`landlock.py`) is always strict.

`wrap` also chooses the MACHINE. Where the policy's `place` sends a command to the virtual machine
it is the client command that carries it there, with the same rules for the wrapper in the guest —
whatever the mode says, and never the jail instead.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import tempfile
from contextlib import AbstractContextManager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import rsched
from rsched.core import scratch
from rsched.core.paths import expand
from rsched.permissions import reach, rundepth
from rsched.utils import catalog

from . import grantroots, landlock, owncode, ownseal, rootseal
from .machine import client
from .machine.place import Place, place_of, staged
from .refusal import JailUnavailableError, SandboxRefusal

if TYPE_CHECKING:
    from rsched.config.server import ServerConfig

#: System trees every command needs to execute at all: interpreters, libraries, certificates and
#: DNS, `/proc` and `/sys`, host service logs. The daemon user's HOME is deliberately absent, so
#: the secrets store, `~/.credentials` and `~/.ssh` stay invisible.
SYSTEM_RO = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc", "/opt",
             "/run", "/sys", "/proc", "/var/log")
SYSTEM_RW = ("/dev",)
#: The host's temporary folders: what a command has for its temporary files when no run is
#: behind it, and in the virtual machine, whose own they are. A run's commands have the run's
#: scratch folder in their place (`core/scratch.py`), so a file of theirs is never kept in the
#: host's memory and ends with the run.
HOST_TMP = ("/tmp", "/var/tmp")  # noqa: S108 — jail roots, not temp-file handling
#: The box-wide locks of the scheduler's own gate and merge, which live in the host's `/tmp` and
#: which a routine that works on the scheduler takes from inside its jail: single files, opened
#: as they are, and made first, since a jail without `/tmp` cannot create one.
HOST_LOCKS = ("/tmp/rsched-gates.lock", "/tmp/rsched-merge.lock")  # noqa: S108 — named locks, not temp-file handling
#: HOME-scoped toolchain, read-only: launchers, the git and gh identity a util pushes with, the
#: host `claude` CLI install, and uv's managed Pythons, the scheduler's own among them.
HOME_RO = (".local/bin", ".local/share/claude", ".local/share/uv", ".gitconfig", ".config/git",
           ".config/gh")
#: HOME-scoped tool state, read-write except what the scheduler itself executes (`owncode`): the
#: XDG cache and state dirs, the `claude` CLI's session state.
HOME_RW = (".cache", ".local/state", ".claude", ".claude.json")
#: Those of the above that hold a signed-in login. The machine does not have them: a login folder
#: enters it only for a call that declares the folder and was granted it.
HOME_LOGINS = (".claude", ".claude.json", ".config/gh")

#: Operator-staged asset dirs under the routines home that every run may READ whatever the
#: routine was granted — host resources no single routine owns.
_SHARED_RO_UNDER_ROUTINES = (".control/nopecha-extension",)

#: The `ServerConfig` fields naming a home whose directories each hold a `routine.yaml`.
_RUN_HOMES = ("routines_home", "conversations_home", "background_home")

#: The longest spec one call may carry, some 50,000 entries: half of the 2 MiB the kernel gives a
#: command line, the rest being the call's own arguments and environment.
MAX_SPEC_BYTES = 1024 * 1024


@dataclass(frozen=True)
class SandboxPolicy:
    """One caller's jail inputs: the server's mode and the RUN-derived filesystem roots.

    `read_roots` and `write_roots` are grants, seen only by a callable that declares them.
    `own_dir` is no grant and is still narrowed: `recipe_unlocked` lifts the recipe's write seal,
    and `run_depth` says which previous run directories stay readable — None for a policy with
    no run behind it, which falls to the closed default (`ownseal.mount_own_dir`).
    `routine_dirs` (`reach.routine_dirs`) and `homes` say where a write root may meet a sealed
    path (`rootseal`); without the first, `own_dir` is the routine.
    """

    mode: str = "permissive"
    read_roots: tuple[Path, ...] = ()
    write_roots: tuple[Path, ...] = ()
    own_dir: Path | None = None
    recipe_unlocked: bool = False
    run_depth: rundepth.Scope | None = None
    routine_dirs: tuple[Path, ...] = ()
    homes: tuple[Path, ...] = ()
    #: The run's place in the virtual machine; None for a command that belongs to no routine.
    place: Place | None = None

    def in_machine(self, *, screen: bool = False) -> bool:
        """Does a command under this policy run in the virtual machine? `screen` says that it
        drives the routine's screen.
        """
        return self.place is not None and self.place.takes(screen=screen)

    def command(self) -> AbstractContextManager[None]:
        """Entered around composing and running one command, so that the run's lease on the machine
        is not given back under it.
        """
        return contextlib.nullcontext() if self.place is None else self.place.command()


def shared_read_roots(server) -> tuple[Path, ...]:
    """The operator-staged asset dirs that exist under `server`'s routines home — none for a
    server object that carries no routines home.
    """
    home = getattr(server, "routines_home", None)
    if home is None:
        return ()
    return tuple(p for rel in _SHARED_RO_UNDER_ROUTINES
                 if os.path.exists(p := Path(home) / rel))  # noqa: PTH110 — False, never a raise, for a home that cannot be searched


def run_homes(server) -> tuple[Path, ...]:
    """The homes `server` names whose directories are runs' own — none for a server object that
    carries none.
    """
    return tuple(Path(home) for field in _RUN_HOMES
                 if (home := getattr(server, field, None)) is not None)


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
                         routine_dirs=tuple(reach.routine_dirs(ctx)),
                         homes=run_homes(ctx.server),
                         place=place_for_ctx(ctx))


def place_for_ctx(ctx) -> Place:
    """A live run's place in the machine: the one its root run settled at the start, or, for a
    context no run set up, the routine's own without a lease.
    """
    return ctx.place or place_of(ctx.server, ctx.routine)


def base_policy(server: ServerConfig, place: Place | None = None) -> SandboxPolicy:
    """The policy without routine roots, the toolchain and the util library only: a daemon-side
    util call, or a util selftest — in the machine when `place` is that of a run which works there.
    """
    return SandboxPolicy(mode=server.sandbox, place=place)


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
    rw = [*SYSTEM_RW, *temporary()]
    for rel in HOME_RW:
        opened = owncode.writable(home / rel)
        rw += opened
        if opened != [str(home / rel)]:
            ro.append(str(home / rel))
    return ro, rw


def machine_toolchain() -> tuple[list[str], list[str]]:
    """`toolchain` for a command in the machine, where the home is the user's own disk: its caches
    are open whole, since nothing the scheduler executes lies in them, and no login is there.
    """
    home = Path.home()
    ro = [*SYSTEM_RO, sys.prefix, sys.base_prefix,
          *(str(home / rel) for rel in HOME_RO if rel not in HOME_LOGINS)]
    if uv := shutil.which("uv"):
        ro.append(str(Path(uv).resolve().parent))
    # a run's scratch folder is the host's: the machine's own /tmp is what a command has there
    rw = [*SYSTEM_RW, *HOST_TMP, *([] if scratch.current() else [tempfile.gettempdir()]),
          *(str(home / rel) for rel in HOME_RW if rel not in HOME_LOGINS)]
    return ro, rw


def temporary() -> list[str]:
    """Where a jailed command on the host may keep temporary files: the run's scratch folder and
    nothing of the host's `/tmp` but the named locks, or, with no run behind the command, the
    host's temporary folders as they are.
    """
    own = scratch.current()
    if own is None:
        return [*HOST_TMP, tempfile.gettempdir()]
    for lock in HOST_LOCKS:
        with contextlib.suppress(OSError):
            if not os.path.lexists(lock):
                Path(lock).touch()
    return [str(own), *HOST_LOCKS]


def engine_package() -> Path:
    """The `rsched` package THIS process runs: what a script declaring the API imports. An
    editable install keeps it in a source tree outside every toolchain root.
    """
    return Path(rsched.__file__).resolve().parent


def mounted_roots(policy: SandboxPolicy, *, engine_api: bool = False) -> list[str]:
    """Every host path a command under `policy` can reach: the toolchain, the routine's own dir
    and the granted roots.

    Deliberately WIDER than the real ruleset and never narrower (the own dir is carved child by
    child, a private store admitted per util): its one consumer is a diagnostic that says "this
    path is outside your jail", which may stay silent about a path but must never wrongly accuse
    the jail of blocking one.
    """
    ro, rw = machine_toolchain() if policy.in_machine() else toolchain()
    roots = [*ro, *rw]
    if engine_api:
        roots.append(str(engine_package()))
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


def wrap(cmd: list[str], *, policy: SandboxPolicy, libraries_home: Path,
         net: bool, fs_roots: bool, fs_paths: tuple[tuple[str, str], ...],
         engine_api: bool = False, screen: bool = False) -> list[str]:
    """The command that actually runs: the machine's client where the policy's place sends `cmd`
    there; else `cmd` behind the `landlock.py` child wrapper when the jail engages, and `cmd`
    itself when the mode says (or allows) running bare. Raises `SandboxRefusal` when it must not
    run at all.

    `fs_roots` and `fs_paths` are the callable's declaration of which granted roots it needs:
    `fs_roots` takes them wholesale (a util acting on caller-supplied paths, every script and
    shell command); `fs_paths` names `(mode, path)` private stores mounted for the declarer
    alone. `engine_api` adds the engine's own package, read-only. `net=False` denies all TCP.
    `screen` says that the command drives the routine's screen, which only the machine has.
    """
    # An unstat-able root is decided first, so no later step raises on it or misreads it as a
    # planted link; links go before anything creates a directory through one.
    grantroots.refuse_unreadable(policy)
    policy = grantroots.drop_unreadable(policy)
    policy = grantroots.without_planted_links(policy)
    grantroots.ensure_write_roots(policy)   # mode-independent: the grant implies the directory
    if screen and policy.place is None:
        raise SandboxRefusal("this command drives a routine's screen, and it was not started for "
                             "a routine")
    if policy.place is not None and policy.in_machine(screen=screen):
        rules, _ = _composed(policy, libraries_home, net=net, fs_roots=fs_roots,
                             fs_paths=fs_paths, engine_api=engine_api, tools=machine_toolchain())
        return _in_machine(cmd, policy, policy.place, rules, screen=screen,
                           shared=_system_shares(libraries_home))
    if policy.mode == "off":
        return list(cmd)
    strict = policy.mode == "strict"
    if not available():
        msg = ("the util sandbox cannot engage: Landlock is unavailable "
               "(kernel < 5.13, LSM not enabled, or seccomp blocks it)")
        if strict:
            raise JailUnavailableError(
                f"{msg} — sandbox mode is 'strict', so utils will not run unsandboxed; "
                f"set `sandbox: permissive` (or off) in config.yaml, or enable Landlock")
        grantroots.warn_once(
            "unavailable", f"{msg} — sandbox mode 'permissive': utils run UNSANDBOXED")
        return list(cmd)
    if not net and landlock.abi_version() < landlock.NET_ABI:
        msg = (f"this util declares net: none, but TCP denial needs Landlock ABI "
               f"{landlock.NET_ABI} (kernel has {landlock.abi_version()})")
        if strict:
            raise JailUnavailableError(
                f"{msg} — sandbox mode is 'strict', so the util will not run")
        grantroots.warn_once("net", f"{msg} — sandbox mode 'permissive': filesystem jail only")
        net = True
    spec, carved = _composed(policy, libraries_home, net=net, fs_roots=fs_roots,
                             fs_paths=fs_paths, engine_api=engine_api, tools=toolchain())
    encoded = landlock.encode(spec)
    if sum(map(len, encoded)) > MAX_SPEC_BYTES:
        largest = max(spec["under"], key=lambda at: len(spec["under"][at]))
        raise SandboxRefusal(
            f"the jail for this call needs {sum(map(len, spec['under'].values()))} path rules, "
            f"more than one command line holds. The write root(s) {', '.join(carved)} hold "
            f"routine or conversation directories, so they are mounted entry by entry, and "
            f"{largest} alone has {len(spec['under'][largest])} entries. Clear that folder out, "
            f"or replace the root(s) in this routine's fs_write_roots with narrower ones.")
    wrapper = str(Path(landlock.__file__).resolve())
    return [sys.executable, wrapper, *encoded, "--", *cmd]


def _system_shares(libraries_home: Path) -> set[str]:
    """What every user of the machine sees without anybody naming it, beside its toolchain."""
    package = engine_package()
    return {str(libraries_home), str(package), str(package.parent)}


def _in_machine(cmd: list[str], policy: SandboxPolicy, place: Place, spec: dict, *, screen: bool,
                shared: set[str]) -> list[str]:
    """`cmd` as the client command that has the machine's broker run it under `spec`."""
    tree = _tree(policy, spec, shared)
    request = {"control": str(client.control_dir()), "user": place.user,
               "lease": None if place.lease is None else place.lease.id(),
               "spec": spec, "screen": screen, "tree": tree,
               # the run's scratch folder is a path of the host's, which the machine has not
               "unset": list(scratch.VARS) if scratch.current() is not None else []}
    encoded = landlock.encode(request)
    if sum(map(len, encoded)) > MAX_SPEC_BYTES:
        raise SandboxRefusal(
            f"this call shows the virtual machine {len(tree)} folders and files, more "
            "than one command line holds. Clear the largest of its folders out, or replace a "
            "write root that holds routine directories with narrower ones.")
    # Isolated: the client is started with the command's own environment, which it only passes on.
    return [sys.executable, "-I", str(Path(client.__file__).resolve()), *encoded, "--", *cmd]


def _tree(policy: SandboxPolicy, spec: dict, shared: set[str]) -> list[dict]:
    """The folders of `spec` that are this call's own, as the protocol's TREE. The machine shows a
    folder at its real path alone, so one that is reached through a link is refused by name.
    """
    own = [] if policy.own_dir is None else [policy.own_dir]
    for root in (*own, *policy.write_roots, *policy.read_roots):
        if root.exists() and os.path.realpath(root) != str(root):
            raise SandboxRefusal(f"{root} goes through a symbolic link, and the virtual machine "
                                 f"shows folders at their real path only: name "
                                 f"{os.path.realpath(root)} instead")
    ro, rw = machine_toolchain()
    known = {*ro, *rw, *rootseal.resolved(rw), *shared}
    own_part = {key: [p for p in spec[key] if p not in known] for key in ("ro", "rw", "ls")}
    return staged({**own_part, "under": spec.get("under")},
                  routine_dirs=map(str, (*own, *policy.routine_dirs)),
                  required=map(str, (*own, *policy.write_roots)))


def run_tree(policy: SandboxPolicy, libraries_home: Path) -> list[dict]:
    """Every folder a run under `policy` may see in the machine: what its lease names."""
    grantroots.refuse_unreadable(policy)
    policy = grantroots.without_planted_links(grantroots.drop_unreadable(policy))
    grantroots.ensure_write_roots(policy)
    spec, _ = _composed(policy, libraries_home, net=True, fs_roots=True, fs_paths=(),
                        engine_api=False, tools=machine_toolchain())
    return _tree(policy, spec, _system_shares(libraries_home))


def _composed(policy: SandboxPolicy, libraries_home: Path, *, net: bool, fs_roots: bool,
              fs_paths: tuple[tuple[str, str], ...], engine_api: bool,
              tools: tuple[list[str], list[str]]) -> tuple[dict, list[str]]:
    """`_spec`, its failure to look at a folder worded as the refusal it is."""
    try:
        return _spec(policy, libraries_home, net=net, fs_roots=fs_roots,
                     fs_paths=fs_paths, engine_api=engine_api, tools=tools)
    except (OSError, RuntimeError) as exc:     # RuntimeError: pathlib's word for a link loop
        where = getattr(exc, "filename", None) or "a granted path"
        raise SandboxRefusal(
            f"the jail for this call cannot be composed: {where} cannot be read "
            f"({getattr(exc, 'strerror', None) or exc}). A folder that holds routine or "
            f"conversation directories must be listable, or their sealed files could not be "
            f"told apart. If its permissions were changed, restore them outside the jail."
        ) from exc


def _spec(policy: SandboxPolicy, libraries_home: Path, *, net: bool, fs_roots: bool,
          fs_paths: tuple[tuple[str, str], ...], engine_api: bool,
          tools: tuple[list[str], list[str]]) -> tuple[dict, list[str]]:
    """The ruleset the wrapper takes, and the write roots it opens entry by entry. The wrapper
    opens real paths only: `rw` and `under` name them, and `real` gives those of the `ro` and
    `ls` paths spelled through a link, whose spelling the virtual machine may need. Raises
    `OSError` when something that must be judged cannot be looked at.
    """
    ro, writable = list(tools[0]), tools[1]
    rw = rootseal.resolved(writable)
    ro.append(str(libraries_home))
    write_roots = list(grantroots.real_roots(policy.write_roots).values())
    read_roots = grantroots.real_roots(policy.read_roots)
    writable_at, readable = tuple(map(Path, write_roots)), tuple(map(Path, read_roots.values()))
    ls: list[str] = []
    if engine_api:
        package = engine_package()
        ro.append(str(package))
        ls.append(str(package.parent))     # the import system lists the folder it searches
    ownseal.mount_own_dir(policy, ro, rw, ls)
    real = dict(zip([*ro, *ls], rootseal.resolved([*ro, *ls]), strict=True)) | read_roots
    granted: list[str] = []
    if fs_roots:
        # The granted roots wholesale, MINUS every path some util claims as a private store:
        # a claim is a statement about the PATH, so it binds every util that did not make it.
        # Compared resolved on both sides, as `grantroots.admit` and Landlock do.
        private = {q.resolve() for q in private_store_paths(libraries_home)}
        ro += [spelled for spelled, at in read_roots.items() if Path(at) not in private]
        granted += [p for p in write_roots if Path(p) not in private]
    # The declarer's own stores are re-admitted, each against the grant that covers it; a write
    # grant carries read.
    for mode, declared in fs_paths:
        if (p := grantroots.admit(declared, writable_at)) is not None:
            if mode == "rw":
                granted.append(str(p))
            else:
                ro.append(str(p))
        elif mode == "ro" and (p := grantroots.admit(declared, readable)) is not None:
            ro.append(str(p))
    mounts = rootseal.mount_write_roots(policy, granted)
    ro += mounts.readable
    rw += mounts.writable
    # Rights are additive downward, so a granted root that IS the routine dir would re-grant
    # read beneath everything `mount_own_dir` just carved: it is dropped from the wholesale
    # mount. READING under a root above the routine dir is not carved but reported to the run
    # (`rundepth.uncarvable`).
    if policy.own_dir is not None:
        own = os.path.realpath(policy.own_dir)
        ro = [p for p in ro if real.get(p, p) != own]
    spec = {"ro": sorted(set(ro)), "rw": sorted(set(rw)),
            "ls": sorted(set(ls)), "net": net,
            "real": {p: real[p] for p in sorted({*ro, *ls}) if real.get(p, p) != p},
            **({"under": mounts.under} if mounts.carved else {})}
    return spec, mounts.carved
