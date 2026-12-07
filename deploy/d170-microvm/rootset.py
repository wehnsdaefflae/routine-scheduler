"""D170 gap-5 PROBE — is a call's WHOLE ROOT SET mountable, composed by the ENGINE? NOT A LIVE PATH.

Nothing in the engine imports this file, and nothing should — the same promise its neighbours
`probe.py` and `fsshare.py` make. It answers the last technical question phase 2-4 left open,
in `README.md`'s own words: gaps 1-4 each mounted ONE directory the probe made itself, so what
is still unproven is "sandbox.policy_for_ctx's per-call ROOT SET mounted into the guest rather
than one probe-made directory".

Why that is a different question rather than "gap 1, four times". Three things change at once:

  * SEVERAL devices per boot. A virtio-fs device is vhost-user, so each share needs its own
    daemon and its own socket, and each must be attached as its own `--fs tag=...` — one tag
    per root, since the guest mounts by tag. Nothing before this booted a guest with more than
    one.
  * THE RIGHTS SPLIT IS THE POINT. A policy's read roots and write roots are different sets,
    and the isolation claim is not "the guest sees the roots" but "the guest sees each root
    with the rights the policy gave it". virtiofsd takes `--readonly`, so the split can be
    enforced per daemon — and this arm proves it the only way that means anything: the guest
    ATTEMPTS a write to a read-only root and that write must FAIL, while the same write into
    a write root succeeds in the same boot.
  * THE SET IS NOT THE PROBE'S TO INVENT. The whole point of a per-call jail is that the call's
    roots are the ones the run was granted — so this arm asks the engine for them. It builds a
    real `SandboxPolicy` through `sandbox.policy_for_ctx` and then reads the mount spec out of
    `sandbox.wrap` itself: the `ro`/`rw` lists in that JSON are literally what Landlock is told
    to enforce today. If the composition changes, this probe's root set changes with it, and a
    future reader cannot mistake a probe-made directory for a granted one.

What this does NOT answer, and must not be read as answering: it does not run inside the engine
(the `src/rsched` seam is a DECISION, not a probe), it does not carve the own-dir the way
`ownseal` does (the engine mounts that child-by-child, with some children sealed, which a
virtiofs tag cannot express — see README's caveats), and it does not measure the cost of N
daemons at scale beyond the N it boots.

usage:
  rootset.py mount   [--roots-read DIR ...] [--roots-write DIR ...] [--quiet-json]
                     boot ONE guest with EVERY root of a real engine-composed policy attached,
                     each as its own device, and prove the rights split survived
  rootset.py compose [--roots-read DIR ...] [--roots-write DIR ...]
                     print the engine-composed root set alone, booting nothing (the cheap check
                     that this probe and the engine still agree)
"""

from __future__ import annotations

import argparse
import json
import secrets
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import fsshare  # noqa: E402 — the sibling probe's proven daemon/boot helpers
import probe  # noqa: E402 — phase 1's image builder and runner

#: The engine's own jail composition. Imported from the repo this worktree IS, so the root set
#: below is the one the live engine would enforce — never a list this file made up.
from rsched import sandbox  # noqa: E402

GUEST_ROOT = "/roots"
#: One file per root, so a mount that silently landed on the wrong tag is visible: the name the
#: host wrote carries the tag it wrote it for.
KNOWN = "root-known.txt"
#: What the guest tries to write into EVERY root, read-only ones included. The read-only roots
#: are where it must fail.
GUEST_WROTE = "guest-wrote.txt"
PROBE_TAG_PREFIX = "d170root"


def tag_for(index: int) -> str:
    """The virtio-fs tag of the index'th share. Mount is BY TAG inside the guest, so a stable,
    position-derived name is what lets the guest script and the host's read-back agree without
    passing the paths into the guest.
    """
    return f"{PROBE_TAG_PREFIX}{index}"


def compose_policy(read_roots: list[Path], write_roots: list[Path],
                   own_dir: Path) -> tuple[object, dict]:
    """A REAL engine policy for a stand-in run, plus the mount spec the jail would enforce.

    The ctx surface is the one `policy_for_ctx` consumes and the engine's own test suite stands
    in for (`tests/test_sandbox.py::_ctx`) — the EFFECTIVE roots, which is config roots plus a
    run's one-time fs grants. `sandbox.wrap` is then asked for the command it would run, and its
    jail spec is the authority on which paths get which rights: it is the same JSON the Landlock
    wrapper reads. Mode is forced to `permissive` so composing a spec never raises on a host
    whose kernel lacks Landlock — this probe reads the spec, it does not engage the jail.
    """
    server = SimpleNamespace(sandbox="permissive", routines_home=None)
    routine = SimpleNamespace(dir=own_dir, fs_read_roots=list(read_roots),
                              fs_write_roots=list(write_roots))
    ctx = SimpleNamespace(server=server, routine=routine,
                          read_roots=lambda: list(routine.fs_read_roots),
                          write_roots=lambda: list(routine.fs_write_roots))
    policy = sandbox.policy_for_ctx(ctx)
    wrapped = sandbox.wrap(["/bin/true"], policy=policy, libraries_home=own_dir,
                           net=False, fs_roots=True, fs_paths=())
    spec: dict = {}
    for arg in wrapped:
        if arg.startswith("{") and '"rw"' in arg:
            spec = json.loads(arg)
            break
    return policy, spec


def shares_from_spec(spec: dict, policy, work: Path) -> list[dict]:
    """One share per GRANTED root of the policy, in the rights the spec gives it.

    Only the policy's own roots are mounted, never the toolchain the spec also carries: the
    toolchain is the host's interpreter tree, which a guest brings for itself (phase 1 bakes
    one into the image). So the spec is consulted for the RIGHTS of each granted root rather
    than for the list of paths — that is the direction in which it is authoritative, and it
    keeps this probe from booting a guest with thirty host paths attached.
    """
    ro = {str(Path(p).resolve()) for p in spec.get("ro", ())}
    rw = {str(Path(p).resolve()) for p in spec.get("rw", ())}
    shares = []
    granted = [(p, "rw") for p in policy.write_roots] + [(p, "ro") for p in policy.read_roots]
    for index, (root, wanted) in enumerate(granted):
        resolved = str(Path(root).resolve())
        in_spec = "rw" if resolved in rw else ("ro" if resolved in ro else None)
        shares.append({"index": index, "tag": tag_for(index), "host_path": str(root),
                       "granted_as": wanted, "jail_spec_says": in_spec,
                       "sock": work / f"{tag_for(index)}.sock",
                       "log": work / f"{tag_for(index)}.log",
                       # the guest mounts every root under one parent, by tag
                       "guest_path": f"{GUEST_ROOT}/{tag_for(index)}"})
    return shares


def seed_roots(shares: list[dict]) -> dict:
    """Put one known file in every root, carrying that root's own tag.

    The content is tag-specific and nonced, so the guest reading "the right bytes" cannot be
    satisfied by a share that mounted the wrong directory, nor by the serial console echoing
    something the host printed earlier.
    """
    seeded = {}
    for share in shares:
        root = Path(share["host_path"])
        root.mkdir(parents=True, exist_ok=True)
        content = (f"D170-GAP5 tag={share['tag']} rights={share['granted_as']} "
                   f"nonce={secrets.token_hex(8)}")
        (root / KNOWN).write_text(content + "\n", encoding="ascii")
        # a stale write from an earlier arm would otherwise read as this boot's success
        (root / GUEST_WROTE).unlink(missing_ok=True)
        seeded[share["tag"]] = content
    return seeded


def guest_script(shares: list[dict]) -> str:
    """The guest's init: mount every tag, read each known file, and TRY to write into each.

    The write is attempted in EVERY root, read-only ones included, because the rights claim is
    only worth something if the refusal is observed: a read-only root whose write fails and a
    write root whose write succeeds, in the same boot, on the same guest. Each result is echoed
    as its own `D170_` line keyed by tag, so a mount that landed on the wrong tag cannot be
    reported as a success of the right one.
    """
    lines = [fsshare.MODPROBE, f"/bin/busybox mkdir -p {GUEST_ROOT}"]
    for share in shares:
        tag, path = share["tag"], share["guest_path"]
        lines += [
            f"/bin/busybox mkdir -p {path}",
            f"/bin/busybox mount -t virtiofs {tag} {path}",
            f'/bin/busybox echo "D170_MOUNT_{tag}=$?"',
            f"/bin/busybox cat {path}/{KNOWN} > /tmp/read-{tag} 2>/dev/null",
            f'/bin/busybox echo "D170_READ_{tag}=$?"',
            f'/bin/busybox echo "D170_BYTES_{tag}=$(/bin/busybox cat /tmp/read-{tag})"',
            # the write attempt: its exit status is the whole point for a read-only root
            f"/bin/busybox echo written-by-guest > {path}/{GUEST_WROTE} 2>/dev/null",
            f'/bin/busybox echo "D170_WRITE_{tag}=$?"',
        ]
    lines += ["/bin/busybox sync",
              f"/bin/busybox echo done > {GUEST_ROOT}/.d170-gap5-done 2>/dev/null",
              '/bin/busybox echo "D170_ALL_DONE=$?"',
              "/bin/busybox sync"]
    return "\n".join(lines)


def parse_guest(out: str, shares: list[dict]) -> dict:
    """Pull each tag's three answers (mount, read, write) out of the serial log."""
    found: dict = {}
    for share in shares:
        tag = share["tag"]
        found[tag] = {"mount_rc": None, "read_rc": None, "write_rc": None, "bytes": None}
    for raw in out.splitlines():
        line = raw.strip()
        for share in shares:
            tag = share["tag"]
            for key, prefix in (("mount_rc", f"D170_MOUNT_{tag}="),
                                ("read_rc", f"D170_READ_{tag}="),
                                ("write_rc", f"D170_WRITE_{tag}="),
                                ("bytes", f"D170_BYTES_{tag}=")):
                if line.startswith(prefix):
                    found[tag][key] = line.split("=", 1)[1]
    return found


def ch_cmd_multi(kernel: Path, image: Path, memory: str,
                 shares: list[dict], *, quiet: bool = True) -> list[str]:
    """Phase 1's command line with ONE `--fs` device per share.

    `shared=on` is added here for the same reason `fsshare.ch_cmd` adds it: cloud-hypervisor
    validates vhost-user configuration before booting anything and exits at once without
    shareable guest memory. Several devices need it exactly once, not once per device.
    """
    if shares and "shared=on" not in memory:
        memory = f"{memory},shared=on"
    cmd = probe.ch_cmd(kernel, image, memory, quiet=quiet)
    for share in shares:
        cmd += ["--fs", f"tag={share['tag']},socket={share['sock']}"]
    return cmd


def verb_compose(opts: argparse.Namespace) -> dict:
    """Print the engine-composed root set, booting nothing."""
    read_roots, write_roots, own = _roots(opts)
    policy, spec = compose_policy(read_roots, write_roots, own)
    shares = shares_from_spec(spec, policy, opts.work)
    return {"mode": "gap5-compose",
            "policy": {"mode": policy.mode,
                       "read_roots": [str(p) for p in policy.read_roots],
                       "write_roots": [str(p) for p in policy.write_roots],
                       "own_dir": str(policy.own_dir)},
            "jail_spec": spec,
            "shares": [{k: str(v) for k, v in s.items()} for s in shares]}


def verb_mount(opts: argparse.Namespace) -> dict:
    """GAP 5: every root of one engine-composed policy, each its own device, rights enforced.

    The verdict has four clauses and each is built so it cannot pass by accident:
      * EVERY root mounted — one `mount -t virtiofs <tag>` per share exited 0 in the guest;
      * EVERY root read its OWN bytes — the tag-specific nonced content, so a share that
        mounted a different root than its tag names cannot pass as that root;
      * EVERY WRITE ROOT took the guest's write — and the host reads back what the guest wrote,
        so a write that landed only in the guest's page cache is not a success;
      * EVERY READ-ONLY ROOT REFUSED it — non-zero in the guest AND no file on the host. This
        is the clause that makes the arm about isolation rather than plumbing: a probe that
        mounted everything read-write would pass the first three.
    """
    read_roots, write_roots, own = _roots(opts)
    opts.work.mkdir(parents=True, exist_ok=True)
    policy, spec = compose_policy(read_roots, write_roots, own)
    shares = shares_from_spec(spec, policy, opts.work)
    if not shares:
        raise fsshare.ShareError("gap 5 needs at least one granted root to mount")
    seeded = seed_roots(shares)

    util_main = fsshare.resolve_util_main(opts.util_main)
    image = opts.work / "initramfs-rootset.cpio"
    built = probe.build_image(opts.rootfs_tar, util_main, b"", guest_script(shares), image)
    mods = None if opts.no_modules else fsshare.append_modules(image, opts.modules)

    report: dict = {"mode": "gap5-rootset", "virtiofsd": fsshare.resolve_virtiofsd(),
                    "policy": {"mode": policy.mode,
                               "read_roots": [str(p) for p in policy.read_roots],
                               "write_roots": [str(p) for p in policy.write_roots],
                               "own_dir": str(policy.own_dir)},
                    "jail_spec": spec,
                    "shares": [{"tag": s["tag"], "host_path": s["host_path"],
                                "granted_as": s["granted_as"],
                                "jail_spec_says": s["jail_spec_says"],
                                "guest_path": s["guest_path"]} for s in shares],
                    "seeded": seeded, "image": built, "modules": mods,
                    "kernel": str(opts.kernel), "util_main": str(util_main)}

    procs: list[subprocess.Popen] = []
    try:
        for share in shares:
            share["log"].unlink(missing_ok=True)
            procs.append(fsshare.start_virtiofsd(Path(share["host_path"]), share["sock"],
                                                 share["log"],
                                                 rw=(share["granted_as"] == "rw")))
        report["virtiofsd_pids"] = [p.pid for p in procs]
        cmd = ch_cmd_multi(opts.kernel, image, opts.memory, shares, quiet=False)
        report["ch_cmd"] = " ".join(cmd)
        wall, code, out, err = probe._run(cmd, timeout=opts.timeout)
        report["boot"] = {"wall_s": round(wall, 4), "exit": code, "devices": len(shares)}
        report["serial"] = out[-4000:]
        report["stderr_tail"] = err[-1200:]
        report["guest"] = parse_guest(out, shares)
    except fsshare.ShareError as exc:
        report["failure"] = {"stage": "virtiofsd-start", "detail": str(exc)}
    finally:
        report["virtiofsd_stop"] = [fsshare.stop_virtiofsd(p) for p in procs]
        report["virtiofsd_logs"] = {s["tag"]: fsshare.tail(s["log"]) for s in shares}

    # --- the host's own read-back: what is actually on disk in each root now --------------
    host: dict = {}
    for share in shares:
        wrote = Path(share["host_path"]) / GUEST_WROTE
        host[share["tag"]] = {
            "guest_write_on_host": wrote.exists(),
            "guest_write_text": (wrote.read_text(errors="replace").strip()
                                 if wrote.exists() else None),
            "listing": sorted(p.name for p in Path(share["host_path"]).iterdir()),
        }
    report["host_check"] = host

    guest = report.get("guest", {})
    per_root = {}
    for share in shares:
        tag, rights = share["tag"], share["granted_as"]
        said = guest.get(tag, {})
        wrote_on_host = host.get(tag, {}).get("guest_write_on_host", False)
        per_root[tag] = {
            "rights": rights,
            "mounted": said.get("mount_rc") == "0",
            "read_its_own_bytes": (said.get("bytes") or "").strip() == seeded.get(tag),
            "write_exit_in_guest": said.get("write_rc"),
            "write_reached_the_host": wrote_on_host,
            # rw: the write must succeed AND be visible to the host.
            # ro: it must fail in the guest AND leave nothing behind.
            "rights_held": ((said.get("write_rc") == "0" and wrote_on_host) if rights == "rw"
                            else (said.get("write_rc") not in (None, "0") and not wrote_on_host)),
        }
    report["per_root"] = per_root
    clauses = {
        "every_root_mounted": all(v["mounted"] for v in per_root.values()),
        "every_root_read_its_own_bytes": all(v["read_its_own_bytes"] for v in per_root.values()),
        "write_roots_took_the_write": all(v["rights_held"] for v in per_root.values()
                                          if v["rights"] == "rw"),
        "read_only_roots_refused_it": all(v["rights_held"] for v in per_root.values()
                                          if v["rights"] == "ro"),
        "roots_mounted": len(per_root),
        # an arm with no read-only root could not have tested the refusal at all
        "had_both_kinds": (any(v["rights"] == "rw" for v in per_root.values())
                           and any(v["rights"] == "ro" for v in per_root.values())),
    }
    clauses["passed"] = all(clauses[k] for k in ("every_root_mounted",
                                                "every_root_read_its_own_bytes",
                                                "write_roots_took_the_write",
                                                "read_only_roots_refused_it",
                                                "had_both_kinds"))
    report["verdict"] = clauses
    (opts.work / "rootset-results.json").write_text(json.dumps(report, indent=1, default=str))
    return report


def _roots(opts: argparse.Namespace) -> tuple[list[Path], list[Path], Path]:
    """The roots this arm stands in for a real call's grants, and the run's own dir.

    Defaults make a two-root call under the probe's own work dir — one read-only, one writable
    — because that is the smallest set that can test the rights split. A caller measuring a
    REAL routine's grants passes them instead.
    """
    base = opts.work / "gap5-roots"
    read_roots = [Path(p) for p in (opts.roots_read or [base / "granted-ro"])]
    write_roots = [Path(p) for p in (opts.roots_write or [base / "granted-rw"])]
    own = Path(opts.own_dir) if opts.own_dir else base / "routine"
    own.mkdir(parents=True, exist_ok=True)
    # Created BEFORE the policy is composed, because the engine's own composition decides what
    # to do about a root that is not there: a write root is created (the grant implies the
    # directory) while a read root is merely warned about once. Composing over paths that do
    # not exist yet would make this probe's root set depend on that asymmetry rather than on
    # the grants — and the warning would be the engine telling the truth about a fiction.
    for root in (*read_roots, *write_roots):
        root.mkdir(parents=True, exist_ok=True)
    return read_roots, write_roots, own


def _args(argv: list[str]) -> argparse.Namespace:
    work = Path("/tmp/d170")  # noqa: S108 — the probe's own scratch dir, as its siblings use
    matched = work / "assets" / "virt-6.12.120-0-virt"
    default_kernel = (matched / "vmlinuz-virt" if (matched / "vmlinuz-virt").exists()
                      else work / "assets" / "vmlinuz-virt")
    parser = argparse.ArgumentParser(description=__doc__ or "")
    parser.add_argument("verb", choices=("mount", "compose"))
    parser.add_argument("--roots-read", action="append", default=None,
                        help="a root the stand-in run holds READ-ONLY (repeatable)")
    parser.add_argument("--roots-write", action="append", default=None,
                        help="a root the stand-in run holds WRITABLE (repeatable)")
    parser.add_argument("--own-dir", default=None)
    parser.add_argument("--kernel", type=Path, default=default_kernel)
    parser.add_argument("--modules", type=Path, default=matched)
    parser.add_argument("--no-modules", action="store_true")
    parser.add_argument("--rootfs-tar", type=Path,
                        default=work / "assets" / "alpine-minirootfs.tar.gz")
    parser.add_argument("--util-main", type=Path, default=None)
    parser.add_argument("--work", type=Path, default=work)
    parser.add_argument("--memory", default="512M")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--quiet-json", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    opts = _args(argv)
    try:
        report = {"mount": verb_mount, "compose": verb_compose}[opts.verb](opts)
    except fsshare.ShareError as exc:
        print(json.dumps({"failure": str(exc)}, indent=1))
        return 2
    if opts.quiet_json:
        report.pop("serial", None)
    print(json.dumps(report, indent=1, default=str))
    verdict = report.get("verdict")
    if verdict is not None and not verdict.get("passed"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
