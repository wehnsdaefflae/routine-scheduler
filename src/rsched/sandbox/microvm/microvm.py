"""ONE selected util call in a micro-VM guest: composed from the call's own jail, launched
through the same runner as the jail, and fallen back from out loud.

The guest runs the jailed command itself, Landlock spec and all, so the guest kernel enforces
the identical ruleset and this module never decides a right — only what EXISTS in the guest:
every root of the spec at its own path, minus what the guest makes for itself (`GUEST_MADE`),
minus the operator's credential stores (`HOME_CREDENTIALS`), with the toolchain's writable
caches as overlays (`HOME_OVERLAYS`). The routine's own directory and every write root the jail
expanded child by child are one writable share each, narrowed by the guest's own Landlock.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, Protocol

from rsched.redaction.captured_output import CapturedOutput
from rsched.sandbox import landlock, sandboxprofile
from rsched.sandbox.sandbox import SandboxRefusal

from . import guest, launch

if TYPE_CHECKING:
    from collections.abc import Callable


class Outcome(Protocol):
    """What this module reads of one finished command — the process runner's result, which is
    defined in a package above this one.
    """

    @property
    def returncode(self) -> int: ...
    @property
    def stderr(self) -> CapturedOutput: ...
    @property
    def timed_out(self) -> bool: ...
    @property
    def aborted(self) -> bool: ...
    @property
    def cancelled(self) -> bool: ...


#: Made by the guest init, never shared from the host: with no host `/proc`, no host
#: process's environment is readable from inside.
GUEST_MADE = ("/proc", "/sys", "/dev", "/run", "/tmp", "/var/tmp", "/var/log")  # noqa: S108 — guest-side mount points, not temp-file handling
#: Never shared: the stores a signed-in CLI keeps its login in. A selected call declares no
#: credential; the jail lists them only because every util shares its toolchain.
HOME_CREDENTIALS = (".claude", ".claude.json", ".config/gh")
#: Shared as an overlay — readable as on the host, written into guest memory — so one call
#: cannot plant code every later call runs.
HOME_OVERLAYS = (".cache", ".local/state")
#: The guest's size. Memory is touched lazily, so this is a ceiling, not a reservation.
CPUS, MEM_MB = 2, 1024
CMDLINE = "console=ttyS0 quiet panic=0"
#: How each `how` ranks: a share covers a nested root it grants at least as much as.
_RANK = {"ro": 0, "ov": 1, "rw": 2}


class Prepared(NamedTuple):
    """One call ready to launch: the launcher command, and its control directory."""

    cmd: list[str]
    ctl: Path


#: Where call directories live, under HOME: outside every jail's view, since one carries the
#: call's env. The container's entrypoint makes it.
WORK_ROOT = Path(".local/share/rsched-vm")


def work_root() -> Path:
    """The call-directory root (`WORK_ROOT`), made on first use where its parent allows."""
    root = Path.home() / WORK_ROOT
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def _spec(cmd: list[str]) -> dict | None:
    """The Landlock spec of a jailed command, or None when `cmd` was not wrapped."""
    wrapper = str(Path(landlock.__file__).resolve())
    decoded = landlock.decode(cmd[2:]) if len(cmd) > 1 and cmd[1] == wrapper else None
    return decoded[0] if decoded else None


def _within(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _spellings(names: tuple[str, ...]) -> list[str]:
    """Each HOME-relative path as written and as the path it really is: a spec names what it
    opens for writing by the second.
    """
    written = [f"{Path.home()}/{n}" for n in names]
    return list(dict.fromkeys([*written, *map(os.path.realpath, written)]))


def _candidates(spec: dict, own: str | None) -> dict[str, str] | str:
    """`{path: how}` for every root the guest must see — before nesting is folded."""
    secret = _spellings(HOME_CREDENTIALS)
    overlay = _spellings(HOME_OVERLAYS)
    granted = set(spec.get("granted") or ())
    rows: dict[str, str] = {}
    whole = [*(spec.get("carved") or ()), *([own] if own else ())]
    listed = [("ro", p) for p in spec.get("ls") or ()] + [("ro", p) for p in spec.get("ro") or ()]
    for how, path in [*listed, *(("rw", p) for p in spec.get("rw") or ())]:
        path = os.path.normpath(str(path))
        if path in GUEST_MADE or any(_within(path, w) for w in whole) \
                or any(_within(path, s) for s in secret) or not os.path.lexists(path):
            continue
        if path in overlay or (path not in granted and any(_within(path, o) for o in overlay)):
            how = "ov"
        if how == "rw" and Path(path).is_file() and not Path(path).is_symlink():
            return f"its write root {path} is a file, and a guest shares directories"
        if _RANK[how] >= _RANK.get(rows.get(path, "ro"), 0):
            rows[path] = how
    return rows | dict.fromkeys(whole, "rw")


def compose(spec: dict, own_dir: Path | None) -> tuple[list[tuple[str, str, str]], int] | str:
    """The guest's mount table — `(source, path, how)` rows the init applies in order — and how
    many shares it needs; or why this call cannot be given a guest.
    """
    own = str(Path(own_dir).resolve()) if own_dir else None
    rows = _candidates(spec, own)
    if isinstance(rows, str):
        return rows
    links: list[tuple[str, str, str]] = []
    dirs: dict[str, str] = {}
    files: list[str] = []
    for path, how in sorted(rows.items()):
        if Path(path).is_symlink():
            links.append((str(Path(path).readlink()), path, "link"))
            continue
        if any(_within(path, a) and _RANK[dirs[a]] >= _RANK[how] for a in dirs):
            continue
        if Path(path).is_file():
            files.append(path)
        else:
            dirs[path] = how
    table = [("-", str(Path.home()), "home"), *links]
    ordered = sorted(dirs, key=lambda p: (p.count("/"), p))
    table += [(f"s{i}", path, dirs[path]) for i, path in enumerate(ordered)]
    table += [(f"f{i}", path, "file") for i, path in enumerate(files)]
    if len(ordered) + 1 > sandboxprofile.SHARE_CEILING:
        return (f"it needs {len(ordered) + 1} shares and a guest holds "
                f"{sandboxprofile.SHARE_CEILING}")
    return table, len(ordered)


def _copied(real: str, to: Path) -> bool:
    """Copy the file `real` for the guest; False when a link has taken its place."""
    if (fd := launch.open_shared(real, os.O_RDONLY)) is None:
        return False
    with os.fdopen(fd, "rb") as src, to.open("wb") as dst:
        shutil.copyfileobj(src, dst)
    return True


def prepare(cmd: list[str], *, env: dict[str, str], cwd: Path,
            own_dir: Path | None) -> Prepared | str:
    """Write one call's control directory and return the launcher command — or the reason the
    call cannot have a guest, which the caller turns into a fallback or a refusal.
    """
    spec = _spec(cmd)
    if spec is None:
        return "the Landlock jail is not engaged for it, so it has no root set to share"
    composed = compose(spec, own_dir)
    if isinstance(composed, str):
        return composed
    table, _ = composed
    real = spec.get("real") or {}
    shared = [p for _, p, how in table if how in _RANK]
    if not any(_within(str(cwd), p) for p in shared):
        return f"its working directory {cwd} is not among its roots"
    ctl = Path(tempfile.mkdtemp(prefix="call-", dir=work_root()))
    (ctl / "files").mkdir()
    for tag, path, how in table:
        if how == "file" and not _copied(real.get(path, path), ctl / "files" / tag):
            shutil.rmtree(ctl, ignore_errors=True)
            return f"{path} was replaced after the call was composed"
    (ctl / "mounts").write_text("".join(f"{s}\t{p}\t{h}\n" for s, p, h in table), encoding="utf-8")
    (ctl / "ids").write_text(f"{os.getuid()}:{os.getgid()}\n", encoding="utf-8")
    (ctl / "python").write_text(f"{sys.executable}\n", encoding="utf-8")
    shutil.copyfile(guest.__file__, ctl / "guest.py")
    shutil.copyfile(landlock.__file__, ctl / "landlock.py")
    call = {"cmd": [cmd[0], "/.vm/ctl/landlock.py", *cmd[2:]], "env": env, "cwd": str(cwd),
            "uid": os.getuid(), "gid": os.getgid()}
    fd = os.open(ctl / "call.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(call, fh)
    image = sandboxprofile.GUEST_DIR
    spec_out = {"shares": [{"tag": "ctl", "dir": str(ctl), "real": os.path.realpath(ctl),
                          "ro": False},
                         *({"tag": s, "dir": p, "real": real.get(p, p), "ro": h != "rw"}
                           for s, p, h in table if h in _RANK)],
              "net": bool(spec.get("net")), "taps": sandboxprofile.taps(),
              "tap_locks": str(work_root() / "taps"),
              "virtiofsd": shutil.which("virtiofsd"),
              "hypervisor": shutil.which("cloud-hypervisor"),
              "kernel": str(image / "vmlinuz"), "initramfs": str(image / "initramfs.cpio.gz"),
              "cmdline": CMDLINE, "cpus": CPUS, "mem_mb": MEM_MB}
    (ctl / "launch.json").write_text(json.dumps(spec_out), encoding="utf-8")
    return Prepared([sys.executable, str(Path(launch.__file__).resolve()), str(ctl)], ctl)


def _prefixed[O: Outcome](res: O, note: str) -> O:
    """`res` with `note` ahead of its stderr."""
    stderr = CapturedOutput(note + res.stderr, truncated=res.stderr.capture_truncated)
    # The runner's result is a dataclass, which a Protocol cannot say.
    return replace(res, stderr=stderr)  # type: ignore[type-var]


def _interrupted(res: Outcome) -> bool:
    """Did a deadline, an abort or a cancel end it? Then the isolation explains nothing."""
    return res.timed_out or res.aborted or res.cancelled


def _noted[O: Outcome](res: O, why: str | None) -> O:
    """`res` with the fallback's reason ahead of its stderr — the run is told, never left out.
    A refusal by the jail stays as it is: nothing ran, and its opening words say so.
    """
    if not why or landlock.refusal(res.returncode, res.stderr):
        return res
    return _prefixed(res, f"[isolation] this call's profile selects a micro-VM, but {why} — it "
                          f"ran in the Landlock jail instead\n")


def withheld(spec: dict) -> list[str]:
    """The `HOME_CREDENTIALS` stores THIS call's jail listed and the guest did not share — the
    logins a signed-in CLI cannot find inside the guest. This call's, not the whole constant:
    a call that listed none lost none.
    """
    listed = [*(spec.get("ls") or ()), *(spec.get("ro") or ()), *(spec.get("rw") or ())]
    paths = [os.path.normpath(str(p)) for p in listed]
    return [c for c in HOME_CREDENTIALS
            if any(_within(p, s) for p in paths for s in _spellings((c,)))]


def _attributed[O: Outcome](res: O, spec: dict) -> O:
    """`res` with its guest provenance ahead of its stderr when the command FAILED in the guest.

    A guest that booted and then failed inside would otherwise show only the tool's own
    complaint, with nothing naming the guest or the stores it withheld — which are the whole
    reason a credentialed command fails there. Only on a non-zero exit, never on an interrupt.
    """
    if res.returncode == 0 or _interrupted(res) or landlock.refusal(res.returncode, res.stderr):
        return res
    lost = withheld(spec)
    return _prefixed(res, (
        "[isolation] this call ran in a micro-VM guest, not the Landlock jail, and failed "
        + (f"there: the guest withheld your credential stores ({', '.join(lost)}), so a "
           f"signed-in tool inside it finds no login\n" if lost else
           "inside it; no credential store was withheld from it\n")))


def run[O: Outcome](cmd: list[str], go: Callable[[list[str]], O], *, mode: str,
                    profile: str | None, own_dir: Path | None, env: dict[str, str],
                    cwd: Path) -> O:
    """Run one jailed `cmd` through `go` (the process runner bound to this call), in a guest
    when its profile selects one and the host can give it.

    A fallback is SAID, never silent: under `permissive` a call that cannot get a guest runs in
    the jail with the reason on its stderr; under `strict` it raises `SandboxRefusal`. After
    launch that holds only while the guest never STARTED the call — one that began is never
    run a second time.
    """
    try:
        decided = sandboxprofile.decide(profile, mode=mode, unavailable=(
            sandboxprofile.vm_available() if profile and mode != "off" else None))
    except sandboxprofile.VmUnavailableError as exc:
        raise SandboxRefusal(str(exc)) from exc
    if decided["isolation"] != sandboxprofile.MICROVM:
        return _noted(go(cmd), decided["fell_back"])
    prepared = prepare(cmd, env=env, cwd=cwd, own_dir=own_dir)
    if isinstance(prepared, str):
        if mode == "strict":
            raise SandboxRefusal(f"vm_isolation is 'strict' and this call cannot have a guest: "
                                 f"{prepared} — the util will not run")
        return _noted(go(cmd), prepared)
    try:
        res = go(prepared.cmd)
        never_started = (res.returncode == launch.LAUNCH_FAILED
                         and not (prepared.ctl / "started").exists()
                         and not _interrupted(res))
        if never_started and mode != "strict":
            why = str(res.stderr).strip().splitlines()
            return _noted(go(cmd), f"its guest did not start ({why[-1][:300] if why else ''})")
        return _attributed(res, _spec(cmd) or {})
    finally:
        shutil.rmtree(prepared.ctl, ignore_errors=True)
