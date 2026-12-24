"""ONE selected util call in a micro-VM guest (D170): composed from the call's own jail, launched
through the same runner as the jail, and fallen back from out loud.

WHAT THE GUEST RUNS is the jailed command itself — `sandbox.wrap`'s output, Landlock spec and
all — so the guest kernel enforces the identical ruleset and this module never decides a right.
It decides what EXISTS in the guest:

- every root of the call's jail spec, shared at its own path, read-only or writable as the spec
  says, one `virtiofsd` each — EXCEPT
- what the guest makes for itself (`GUEST_MADE`): no host `/proc`, so no host process's
  environment is readable from inside, and no host `/tmp`;
- the operator's credential stores under HOME (`HOME_CREDENTIALS`): a selected call declares no
  credential, and the jail lists them only because every util shares its toolchain;
- the toolchain's writable caches (`HOME_OVERLAYS`), which become an OVERLAY — read through,
  written into guest memory — so one call cannot plant code every later call runs;
- the routine's own directory, ONE writable share: the guest's Landlock carves it exactly as the
  jail's does (`ownseal`), and `run_jailed`'s seal check still names a changed `routine.yaml`.

A FALLBACK IS SAID, NEVER SILENT (`sandboxprofile.decide`). Under `permissive` a call that cannot
get a guest runs in the jail with the reason on its stderr; under `strict` it is refused. After
launch that holds only while the guest never STARTED the call (`microvm_launch.LAUNCH_FAILED`
with no `started` file): a call that began is never run a second time.

AND A GUEST THAT FAILED INSIDE SAYS SO TOO (`_attributed`). A booted guest used to be silent,
so a command that failed in it for want of a login showed only its own complaint — `fatal:
could not read Username` — with nothing naming the guest or the stores it withheld, and
attribution cost a run an evening. A non-zero exit from a guest therefore carries one line of
provenance naming this call's withheld stores (`withheld`).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from rsched.redaction.captured_output import CapturedOutput
from rsched.sandbox import landlock, sandboxprofile
from rsched.sandbox.sandbox import SandboxRefusal

from . import microvm_guest, microvm_launch

if TYPE_CHECKING:
    from collections.abc import Callable

#: Made by the guest init, never shared from the host.
GUEST_MADE = ("/proc", "/sys", "/dev", "/run", "/tmp", "/var/tmp", "/var/log")  # noqa: S108 — guest-side mount points, not temp-file handling
#: Never shared: the stores a signed-in CLI keeps its login in.
HOME_CREDENTIALS = (".claude", ".claude.json", ".config/gh")
#: Shared as an overlay: readable as on the host, writes stay in the guest.
HOME_OVERLAYS = (".cache", ".local/share/uv", ".local/state")
#: The guest's size. Memory is touched lazily, so this is a ceiling, not a reservation.
CPUS, MEM_MB = 2, 1024
CMDLINE = "console=ttyS0 quiet panic=0"
#: How each `how` ranks: a share covers a nested root it grants at least as much as.
_RANK = {"ro": 0, "ov": 1, "rw": 2}


class Prepared(NamedTuple):
    cmd: list[str]
    ctl: Path


#: Where call directories live, under HOME: outside every jail's view, since one carries the
#: call's env. The container's entrypoint makes it, as a bind mount leaves its parent root's.
WORK_ROOT = Path(".local/share/rsched-vm")


def work_root() -> Path:
    """The call-directory root (`WORK_ROOT`), made on first use where its parent allows."""
    root = Path.home() / WORK_ROOT
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def _spec(cmd: list[str]) -> dict | None:
    """The Landlock spec of a jailed command, or None when `cmd` was not wrapped."""
    wrapper = str(Path(landlock.__file__).resolve())
    if len(cmd) > 3 and cmd[1] == wrapper and cmd[3] == "--":
        spec = json.loads(cmd[2])
        return spec if isinstance(spec, dict) else None
    return None


def _within(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _candidates(spec: dict, own: str | None) -> dict[str, str] | str:
    """`{path: how}` for every root the guest must see — before nesting is folded."""
    home = str(Path.home())
    secret = [f"{home}/{c}" for c in HOME_CREDENTIALS]
    overlay = {f"{home}/{c}" for c in HOME_OVERLAYS}
    rows: dict[str, str] = {}
    listed = [("ro", p) for p in spec.get("ls") or ()] + [("ro", p) for p in spec.get("ro") or ()]
    for how, path in [*listed, *(("rw", p) for p in spec.get("rw") or ())]:
        path = os.path.normpath(str(path))
        if path in GUEST_MADE or (own and _within(path, own)) \
                or any(_within(path, s) for s in secret) or not os.path.lexists(path):
            continue
        how = "ov" if path in overlay else how
        if how == "rw" and Path(path).is_file() and not Path(path).is_symlink():
            return f"its write root {path} is a file, and a guest shares directories"
        if _RANK[how] >= _RANK.get(rows.get(path, "ro"), 0):
            rows[path] = how
    if own:
        rows[own] = "rw"
    return rows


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


def prepare(cmd: list[str], *, env: dict, cwd: Path, own_dir: Path | None) -> Prepared | str:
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
    shared = [p for _, p, how in table if how in _RANK]
    if not any(_within(str(cwd), p) for p in shared):
        return f"its working directory {cwd} is not among its roots"
    ctl = Path(tempfile.mkdtemp(prefix="call-", dir=work_root()))
    (ctl / "files").mkdir()
    for tag, path, how in table:
        if how == "file":
            shutil.copyfile(path, ctl / "files" / tag)
    (ctl / "mounts").write_text("".join(f"{s}\t{p}\t{h}\n" for s, p, h in table), encoding="utf-8")
    (ctl / "ids").write_text(f"{os.getuid()}:{os.getgid()}\n", encoding="utf-8")
    (ctl / "python").write_text(f"{sys.executable}\n", encoding="utf-8")
    shutil.copyfile(microvm_guest.__file__, ctl / "guest.py")
    shutil.copyfile(landlock.__file__, ctl / "landlock.py")
    call = {"cmd": [cmd[0], "/.vm/ctl/landlock.py", *cmd[2:]], "env": env, "cwd": str(cwd),
            "uid": os.getuid(), "gid": os.getgid()}
    fd = os.open(ctl / "call.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(call, fh)
    guest = sandboxprofile.GUEST_DIR
    launch = {"shares": [{"tag": "ctl", "dir": str(ctl), "ro": False},
                         *({"tag": s, "dir": p, "ro": h != "rw"}
                           for s, p, h in table if h in _RANK)],
              "net": bool(spec.get("net")), "taps": sandboxprofile.taps(),
              "tap_locks": str(work_root() / "taps"),
              "virtiofsd": shutil.which("virtiofsd"),
              "hypervisor": shutil.which("cloud-hypervisor"),
              "kernel": str(guest / "vmlinuz"), "initramfs": str(guest / "initramfs.cpio.gz"),
              "cmdline": CMDLINE, "cpus": CPUS, "mem_mb": MEM_MB}
    (ctl / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
    return Prepared([sys.executable, str(Path(microvm_launch.__file__).resolve()), str(ctl)], ctl)


def _noted(res, why: str | None):
    """`res` with the fallback's reason ahead of its stderr — the run is told, never left out."""
    if not why:
        return res
    note = (f"[isolation] this call's profile selects a micro-VM, but {why} — it ran in the "
            f"Landlock jail instead\n")
    return replace(res, stderr=CapturedOutput(note + res.stderr,
                                              truncated=res.stderr.capture_truncated))


def withheld(spec: dict) -> list[str]:
    """The `HOME_CREDENTIALS` stores THIS call's jail listed and the guest did not share.

    What `_candidates` silently drops, named. The guest enforces the jail's own Landlock spec,
    so a store the jail granted and the guest never mounted is exactly the login a signed-in
    CLI cannot find inside the guest. Attribution needs this call's stores rather than the whole
    constant: a call that listed none lost none, and naming all three then would be a guess.
    """
    home = str(Path.home())
    listed = [*(spec.get("ls") or ()), *(spec.get("ro") or ()), *(spec.get("rw") or ())]
    paths = [os.path.normpath(str(p)) for p in listed]
    return [c for c in HOME_CREDENTIALS if any(_within(p, f"{home}/{c}") for p in paths)]


def _attributed(res, spec: dict):
    """`res` with its guest provenance ahead of its stderr when the command FAILED in the guest.

    A fallback is said out loud (`_noted`) and a guest that works needs no words, but a guest
    that BOOTED and then failed inside said nothing at all — and the stores it withheld are the
    whole reason a credentialed command fails there. Without this line the only visible symptom
    is the tool's own complaint (`fatal: could not read Username`), nothing in the run names the
    guest, and attributing one such failure cost a run an evening. So: only on a non-zero exit,
    and never on a deadline, abort or cancel, where the isolation explains nothing.
    """
    if getattr(res, "returncode", 0) == 0 or any(
            getattr(res, k, False) for k in ("timed_out", "aborted", "cancelled")):
        return res
    lost = withheld(spec)
    note = ("[isolation] this call ran in a micro-VM guest, not the Landlock jail, and failed "
            + (f"there: the guest withheld your credential stores ({', '.join(lost)}), so a "
               f"signed-in tool inside it finds no login\n" if lost else
               "inside it; no credential store was withheld from it\n"))
    return replace(res, stderr=CapturedOutput(note + res.stderr,
                                              truncated=res.stderr.capture_truncated))


def run(cmd: list[str], go: Callable[[list[str]], object], *, mode: str, profile: str | None,
        own_dir: Path | None, env: dict, cwd: Path):
    """Run one jailed `cmd` through `go` (`utils_run.run_jailed` bound to this call), in a guest
    when its profile selects one and the host can give it. Raises `SandboxRefusal` under
    `vm_isolation: strict` when it cannot.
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
        never_started = (getattr(res, "returncode", 0) == microvm_launch.LAUNCH_FAILED
                         and not (prepared.ctl / "started").exists()
                         and not any(getattr(res, k, False)
                                     for k in ("timed_out", "aborted", "cancelled")))
        if never_started and mode != "strict":
            why = str(getattr(res, "stderr", "")).strip().splitlines()
            return _noted(go(cmd), f"its guest did not start ({why[-1][:300] if why else ''})")
        return _attributed(res, _spec(cmd) or {})
    finally:
        shutil.rmtree(prepared.ctl, ignore_errors=True)
