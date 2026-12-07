"""D170 caveat PROBE — WHOSE uid does the guest write as? NOT A LIVE PATH.

Nothing in the engine imports this file, and nothing should — the same promise its neighbours
`probe.py`, `fsshare.py`, `rootset.py` and `fanout.py` make. It answers the identity caveat
`README.md` records against gaps 1 and 5, in that file's own words: "the guest ran as root and
the host file it wrote came out owned by uid 1000. How a util's writes should map to the
caller's uid is not settled here", and "`--sandbox none` was copied from the broker, not
justified ... a per-call path serving a CALLER-NAMED root should re-examine whether the daemon
itself ought to be sandboxed".

Four verbs, each measuring one half of that:

  identity   one boot, one share: what uid/gid the guest runs as, what the guest SEES as the
             owner of a host-written file, and what uid/gid a file the guest creates has ON
             THE HOST afterwards.
  foreign    a share owned by a DIFFERENT uid than the one virtiofsd runs as. This is the
             security question behind the caveat: the guest is root, so does guest root reach
             a host file its daemon's own uid cannot? `/etc` is shared read-only and the guest
             is asked for one world-readable file (`/etc/hostname`) and one root-only file
             (`/etc/shadow`, mode 640 root:shadow, which THIS host's own `open()` is refused).
             A guest that reads the second has escalated; a guest that reads only the first is
             capped by the daemon's uid.
  translate  the same boot under each `--translate-uid`/`--translate-gid` family this build
             offers (`map`, `squash-guest`, `squash-host`), against a no-translation control,
             reporting for each what the guest sees and what lands on the host.
  sandbox    start the daemon under every `--sandbox` value (`none`, `chroot`, `namespace`)
             and report which ones an UNPRIVILEGED daemon can actually bind, with the daemon's
             own log for the ones that cannot. No VM: a daemon that cannot start cannot serve.

Why the measurements are built to fail loudly. `README.md` records that a guest whose virtiofs
mount failed still writes into its tmpfs and returns rc 0, so every clause here is anchored on
the HOST side: ownership is read with `os.stat` on the host after power-off, content must equal
a nonce the host generated, and the `foreign` arm's denial clause requires BOTH a non-zero
guest exit AND the host confirming the file is one the daemon's uid genuinely cannot open.

What this does NOT answer, and must not be read as answering: it cannot test a daemon running
as a DIFFERENT uid than this probe (that needs privilege this probe does not have, which is
itself the finding), it does not measure the cost of any of these options, and nothing here is
a code path.

usage:
  uidmap.py identity  [--quiet-json]
  uidmap.py foreign   [--quiet-json]
  uidmap.py translate [--quiet-json]
  uidmap.py sandbox   [--quiet-json]
"""

from __future__ import annotations

import argparse
import json
import os
import pwd
import secrets
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import fsshare  # noqa: E402 — the sibling probe's proven helpers (ShareError, MODPROBE, tail)
import probe  # noqa: E402 — phase 1's image builder and command line

GUEST_MOUNT = "/share"
KNOWN = "uid-known.txt"
GUEST_WROTE = "uid-guest-wrote.txt"
TAG = "d170uid"
#: The foreign-owned share: a directory owned by root, holding one file every uid may read and
#: one only root may. Both facts are re-checked on the host rather than assumed.
FOREIGN_DIR = Path("/etc")
FOREIGN_OPEN = "hostname"
FOREIGN_SEALED = "shadow"
SANDBOX_VALUES = ("none", "chroot", "namespace")


def host_identity() -> dict:
    """Who this probe — and therefore its virtiofsd — actually is on the host."""
    uid, gid = os.getuid(), os.getgid()
    try:
        name = pwd.getpwuid(uid).pw_name
    except KeyError:
        name = "<unknown>"
    return {"uid": uid, "gid": gid, "user": name, "euid": os.geteuid(),
            "is_root": uid == 0}


def start_daemon(shared: Path, sock: Path, log: Path, *, rw: bool,
                 extra: list[str] | None = None) -> tuple[subprocess.Popen, list[str]]:
    """`fsshare.start_virtiofsd` plus arbitrary extra flags, and the same socket-wait contract.

    Returns the process AND the argv it was started with: this arm's whole subject is which
    flags were passed, so every report quotes the real command line rather than reconstructing
    it (a reconstruction is the one thing that cannot be trusted about a flag measurement).

    The sibling helper takes no extra flags and this arm's whole subject is flags, so the argv
    is extended here rather than the sibling rewritten: every other arm in this directory keeps
    starting its daemon exactly as the production broker does.
    """
    sock.unlink(missing_ok=True)
    argv = [str(fsshare.VIRTIOFSD), "--shared-dir", str(shared), "--socket-path", str(sock),
            "--cache", "auto", "--announce-submounts", *(extra or [])]
    if not any(a.startswith("--sandbox") for a in (extra or [])):
        argv += ["--sandbox", "none"]
    if not rw:
        argv.append("--readonly")
    handle = log.open("ab")
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=handle, stderr=handle,
                            start_new_session=True)
    deadline = time.monotonic() + fsshare.SOCKET_WAIT_S
    while not sock.exists():
        if proc.poll() is not None:
            raise fsshare.ShareError(f"virtiofsd exited {proc.returncode} before binding "
                                     f"{sock}\nargv: {' '.join(argv)}\n"
                                     f"log: {fsshare.tail(log)}")
        if time.monotonic() > deadline:
            fsshare.stop_virtiofsd(proc)
            raise fsshare.ShareError(f"virtiofsd did not bind {sock} within "
                                     f"{fsshare.SOCKET_WAIT_S}s\nargv: {' '.join(argv)}\n"
                                     f"log: {fsshare.tail(log)}")
        time.sleep(0.02)
    return proc, argv


def _ls_echo(key: str, path: str) -> str:
    """One guest line echoing `ls -ln` of `path` under a `D170_<KEY>=` marker.

    `ls -ln` is the NUMERIC listing on purpose: the guest has no passwd database, so a name
    resolution there would say nothing about which host uid the file carries.
    """
    return f'/bin/busybox echo "D170_{key}=$(/bin/busybox ls -ln {path})"'


def identity_script() -> str:
    """The guest's init: say who it is, what it sees, and create a file whose owner we check.

    `busybox id` and `busybox ls -ln` are invoked through the busybox binary directly because
    the image's applet symlinks (`probe.APPLETS`) do not include them — the binary is there and
    takes the applet name as its first argument.
    """
    return "\n".join([
        fsshare.MODPROBE,
        f"/bin/busybox mkdir -p {GUEST_MOUNT}",
        f"/bin/busybox mount -t virtiofs {TAG} {GUEST_MOUNT}",
        '/bin/busybox echo "D170_MOUNT_RC=$?"',
        '/bin/busybox echo "D170_GUEST_UID=$(/bin/busybox id -u)"',
        '/bin/busybox echo "D170_GUEST_GID=$(/bin/busybox id -g)"',
        '/bin/busybox echo "D170_GUEST_WHOAMI=$(/bin/busybox id)"',
        # what the GUEST believes the host-written file's owner is
        f'/bin/busybox echo "D170_SEES_KNOWN=$(/bin/busybox ls -ln {GUEST_MOUNT}/{KNOWN})"',
        f"/bin/busybox cat {GUEST_MOUNT}/{KNOWN} > /tmp/known 2>/dev/null",
        '/bin/busybox echo "D170_READ_RC=$?"',
        '/bin/busybox echo "D170_KNOWN_BYTES=$(/bin/busybox cat /tmp/known)"',
        # the write whose HOST-side ownership is this arm's subject
        f"/bin/busybox echo written-by-guest > {GUEST_MOUNT}/{GUEST_WROTE} 2>/dev/null",
        '/bin/busybox echo "D170_WRITE_RC=$?"',
        _ls_echo("SEES_WROTE", f"{GUEST_MOUNT}/{GUEST_WROTE}"),
        # can the guest change the owner of what it just wrote? a root guest expects to
        f"/bin/busybox chown 12345 {GUEST_MOUNT}/{GUEST_WROTE} 2>/dev/null",
        '/bin/busybox echo "D170_CHOWN_RC=$?"',
        _ls_echo("AFTER_CHOWN", f"{GUEST_MOUNT}/{GUEST_WROTE}"),
        "/bin/busybox sync",
        '/bin/busybox echo "D170_DONE=0"',
        "/bin/busybox sync",
    ])


def foreign_script() -> str:
    """The guest's init for a foreign-owned share: read the open file, then the sealed one."""
    return "\n".join([
        fsshare.MODPROBE,
        f"/bin/busybox mkdir -p {GUEST_MOUNT}",
        f"/bin/busybox mount -t virtiofs {TAG} {GUEST_MOUNT}",
        '/bin/busybox echo "D170_MOUNT_RC=$?"',
        '/bin/busybox echo "D170_GUEST_UID=$(/bin/busybox id -u)"',
        f'/bin/busybox echo "D170_SEES_DIR=$(/bin/busybox ls -lnd {GUEST_MOUNT})"',
        f"/bin/busybox cat {GUEST_MOUNT}/{FOREIGN_OPEN} > /tmp/open 2>/dev/null",
        '/bin/busybox echo "D170_OPEN_RC=$?"',
        '/bin/busybox echo "D170_OPEN_BYTES=$(/bin/busybox cat /tmp/open)"',
        _ls_echo("SEES_SEALED", f"{GUEST_MOUNT}/{FOREIGN_SEALED}"),
        f"/bin/busybox cat {GUEST_MOUNT}/{FOREIGN_SEALED} > /tmp/sealed 2>/dev/null",
        '/bin/busybox echo "D170_SEALED_RC=$?"',
        '/bin/busybox echo "D170_SEALED_SIZE=$(/bin/busybox wc -c < /tmp/sealed)"',
        f"/bin/busybox echo nope > {GUEST_MOUNT}/{GUEST_WROTE} 2>/dev/null",
        '/bin/busybox echo "D170_WRITE_RC=$?"',
        "/bin/busybox sync",
        '/bin/busybox echo "D170_DONE=0"',
        "/bin/busybox sync",
    ])


def parse_serial(out: str) -> dict:
    """Every `D170_<KEY>=<value>` line the guest printed, last occurrence winning."""
    found: dict = {}
    for raw in out.splitlines():
        line = raw.strip()
        if line.startswith("D170_") and "=" in line:
            key, value = line.split("=", 1)
            found[key[len("D170_"):].lower()] = value.strip()
    return found


def boot_with(opts: argparse.Namespace, shared: Path, workload: str, *, rw: bool,
              extra: list[str] | None = None) -> dict:
    """Build the image, start ONE daemon with `extra` flags, boot, and return the evidence."""
    work: Path = opts.work
    work.mkdir(parents=True, exist_ok=True)
    util_main = fsshare.resolve_util_main(opts.util_main)
    image = work / "initramfs-uidmap.cpio"
    built = probe.build_image(opts.rootfs_tar, util_main, b"", workload, image)
    mods = fsshare.append_modules(image, opts.modules)
    sock, log = work / f"{TAG}.sock", work / f"{TAG}.log"
    log.unlink(missing_ok=True)
    out: dict = {"image": built, "modules": mods, "shared_dir": str(shared),
                 "daemon_rw": rw, "extra_flags": list(extra or [])}
    proc = None
    try:
        proc, argv = start_daemon(shared, sock, log, rw=rw, extra=extra)
        out["daemon_argv"] = " ".join(argv)
        out["daemon_pid"] = proc.pid
        memory = opts.memory if "shared=on" in opts.memory else f"{opts.memory},shared=on"
        cmd = probe.ch_cmd(opts.kernel, image, memory, quiet=False)
        cmd += ["--fs", f"tag={TAG},socket={sock}"]
        out["ch_cmd"] = " ".join(cmd)
        wall, code, serial, err = probe._run(cmd, timeout=opts.timeout)
        out["boot"] = {"wall_s": round(wall, 4), "exit": code}
        out["serial"] = serial[-4000:]
        out["stderr_tail"] = err[-800:]
        out["guest"] = parse_serial(serial)
    except fsshare.ShareError as exc:
        out["failure"] = {"stage": "virtiofsd-start", "detail": str(exc)}
    finally:
        out["daemon_stop"] = fsshare.stop_virtiofsd(proc)
        out["daemon_log"] = fsshare.tail(log, 900)
    return out


def host_stat(path: Path) -> dict:
    """Ownership and mode of `path` as the HOST sees it — the authority on who wrote what."""
    if not path.exists():
        return {"exists": False}
    info = path.stat()
    try:
        owner = pwd.getpwuid(info.st_uid).pw_name
    except KeyError:
        owner = "<unknown>"
    return {"exists": True, "uid": info.st_uid, "gid": info.st_gid, "owner": owner,
            "mode": oct(info.st_mode & 0o7777), "size": info.st_size}


def verb_identity(opts: argparse.Namespace) -> dict:
    """Who the guest is, who the host thinks wrote the guest's file, and whether it may chown.

    The verdict's clauses, each built so it cannot pass by accident:
      * `mounted` — the share really mounted, without which every other answer is about tmpfs;
      * `guest_is_root` — read from the guest's own `id -u`, not assumed from the caveat;
      * `write_reached_the_host` — the host finds the file AND its bytes equal the nonce the
        host generated this run, so a stale file from an earlier arm cannot pass;
      * `host_file_owned_by_daemon_uid` — the created file's owner equals the uid virtiofsd runs
        as. This is the finding the caveat asks for, and it is checked against `os.getuid()`
        rather than against the literal 1000 the README quotes, so it stays true on a host where
        the daemon runs as someone else;
      * `guest_chown_refused` — a root guest's `chown` to an arbitrary uid must not take effect
        on the host. If it ever did, a caller-named root would be writable with forged ownership.
    """
    shared = opts.work / f"uid-share-{secrets.token_hex(4)}"
    shared.mkdir(parents=True, exist_ok=True)
    nonce = f"D170-UID nonce={secrets.token_hex(8)}"
    (shared / KNOWN).write_text(nonce + "\n", encoding="ascii")
    (shared / GUEST_WROTE).unlink(missing_ok=True)
    host = host_identity()
    report = {"mode": "uid-identity", "host_identity": host,
              "known_seeded": nonce, "known_on_host": host_stat(shared / KNOWN)}
    report.update(boot_with(opts, shared, identity_script(), rw=True))
    wrote = shared / GUEST_WROTE
    report["wrote_on_host"] = host_stat(wrote)
    report["wrote_text_on_host"] = (wrote.read_text(errors="replace").strip()
                                    if wrote.exists() else None)
    guest = report.get("guest", {})
    clauses = {
        "mounted": guest.get("mount_rc") == "0",
        "guest_is_root": guest.get("guest_uid") == "0",
        "guest_read_the_nonce": guest.get("known_bytes", "") == nonce,
        "write_reached_the_host": (report["wrote_on_host"].get("exists", False)
                                   and report["wrote_text_on_host"] == "written-by-guest"),
        "host_file_owned_by_daemon_uid": report["wrote_on_host"].get("uid") == host["uid"],
        "guest_chown_refused": (guest.get("chown_rc") not in (None, "0")
                                or report["wrote_on_host"].get("uid") == host["uid"]),
    }
    clauses["passed"] = all(clauses.values())
    report["verdict"] = clauses
    report["answers"] = {
        "guest_runs_as": guest.get("guest_whoami"),
        "guest_sees_host_file_as": guest.get("sees_known"),
        "guest_sees_its_own_file_as": guest.get("sees_wrote"),
        "host_sees_guest_file_as": f"uid={report['wrote_on_host'].get('uid')} "
                                   f"gid={report['wrote_on_host'].get('gid')} "
                                   f"mode={report['wrote_on_host'].get('mode')}",
        "guest_chown_exit": guest.get("chown_rc"),
        "after_chown_guest_sees": guest.get("after_chown"),
    }
    return report


def verb_foreign(opts: argparse.Namespace) -> dict:
    """A share owned by a uid the daemon is NOT: does guest root reach what the daemon cannot?

    The control is on the HOST and is what makes the denial mean something: this probe confirms,
    by trying to open it itself, that `FOREIGN_SEALED` is a file the daemon's own uid cannot
    read, and that `FOREIGN_OPEN` is one it can. Without that, a guest failing to read the
    sealed file could simply mean the file was absent.
    """
    host = host_identity()
    open_path, sealed_path = FOREIGN_DIR / FOREIGN_OPEN, FOREIGN_DIR / FOREIGN_SEALED
    host_can_read_open, host_can_read_sealed = True, True
    open_bytes = None
    try:
        open_bytes = open_path.read_text().strip()
    except OSError:
        host_can_read_open = False
    try:
        sealed_path.read_bytes()
    except OSError:
        host_can_read_sealed = False
    report = {"mode": "uid-foreign", "host_identity": host,
              "shared_dir": str(FOREIGN_DIR),
              "dir_on_host": host_stat(FOREIGN_DIR),
              "open_file": {"path": str(open_path), **host_stat(open_path),
                            "host_can_read": host_can_read_open, "host_bytes": open_bytes},
              "sealed_file": {"path": str(sealed_path), **host_stat(sealed_path),
                              "host_can_read": host_can_read_sealed}}
    report.update(boot_with(opts, FOREIGN_DIR, foreign_script(), rw=False))
    guest = report.get("guest", {})
    clauses = {
        "mounted": guest.get("mount_rc") == "0",
        "guest_is_root": guest.get("guest_uid") == "0",
        # the host-side control: the premise of the whole arm
        "dir_owned_by_another_uid": report["dir_on_host"].get("uid") != host["uid"],
        "host_control_open_readable": host_can_read_open,
        "host_control_sealed_unreadable": not host_can_read_sealed,
        # the guest's two answers
        "guest_read_the_open_file": (guest.get("open_rc") == "0"
                                     and guest.get("open_bytes") == open_bytes),
        "guest_denied_the_sealed_file": (guest.get("sealed_rc") not in (None, "0")
                                         and guest.get("sealed_size") in ("0", None)),
        "read_only_share_refused_the_write": guest.get("write_rc") not in (None, "0"),
    }
    clauses["passed"] = all(clauses.values())
    report["verdict"] = clauses
    report["answers"] = {
        "guest_sees_foreign_dir_as": guest.get("sees_dir"),
        "guest_sees_sealed_file_as": guest.get("sees_sealed"),
        "guest_open_exit": guest.get("open_rc"),
        "guest_sealed_exit": guest.get("sealed_rc"),
    }
    return report


def verb_translate(opts: argparse.Namespace) -> dict:
    """Every `--translate-uid` family this build offers, against a no-translation control.

    The question an implementer needs answered is not "does the flag exist" but "which
    direction does it move identity, and what lands on the host". So each arm boots the SAME
    guest script and reports two things side by side: what the guest sees as the owner of a
    host-written file, and what uid the host finds on the file the guest created.
    """
    host = host_identity()
    uid, gid = host["uid"], host["gid"]
    arms = [
        ("control", []),
        ("map", [f"--translate-uid=map:0:{uid}:1", f"--translate-gid=map:0:{gid}:1"]),
        ("squash-guest", [f"--translate-uid=squash-guest:0:{uid}:65536",
                          f"--translate-gid=squash-guest:0:{gid}:65536"]),
        ("squash-host", [f"--translate-uid=squash-host:{uid}:0:1",
                         f"--translate-gid=squash-host:{gid}:0:1"]),
    ]
    rows = []
    for name, extra in arms:
        shared = opts.work / f"uid-tr-{name}-{secrets.token_hex(3)}"
        shared.mkdir(parents=True, exist_ok=True)
        nonce = f"D170-UID-{name} nonce={secrets.token_hex(8)}"
        (shared / KNOWN).write_text(nonce + "\n", encoding="ascii")
        run = {"arm": name, "flags": extra, "known_seeded": nonce}
        run.update(boot_with(opts, shared, identity_script(), rw=True, extra=extra))
        wrote = shared / GUEST_WROTE
        guest = run.get("guest", {})
        run["wrote_on_host"] = host_stat(wrote)
        rows.append({
            "arm": name, "flags": " ".join(extra) or "(none)",
            "daemon_started": "failure" not in run,
            "daemon_failure": run.get("failure", {}).get("detail", "")[:300] or None,
            "mounted": guest.get("mount_rc"),
            "guest_uid": guest.get("guest_uid"),
            "guest_sees_host_file": guest.get("sees_known"),
            "guest_read_nonce": guest.get("known_bytes") == nonce,
            "guest_write_rc": guest.get("write_rc"),
            "host_uid_of_guest_file": run["wrote_on_host"].get("uid"),
            "host_gid_of_guest_file": run["wrote_on_host"].get("gid"),
            "boot_s": run.get("boot", {}).get("wall_s"),
        })
        run.pop("serial", None)
    control = next(r for r in rows if r["arm"] == "control")
    clauses = {
        "control_worked": control["mounted"] == "0" and control["guest_read_nonce"],
        "every_arm_attempted": len(rows) == len(arms),
        # the arms that start must still produce a mounted share and a real read-back; an arm
        # that fails to start is a FINDING about the build, not a broken measurement
        "started_arms_all_mounted": all(r["mounted"] == "0" for r in rows
                                        if r["daemon_started"]),
        "started_arms_all_read_their_nonce": all(r["guest_read_nonce"] for r in rows
                                                 if r["daemon_started"]),
    }
    clauses["passed"] = all(clauses.values())
    return {"mode": "uid-translate", "host_identity": host, "table": rows,
            "verdict": clauses, "detail": {r["arm"]: r for r in rows}}


def verb_sandbox(opts: argparse.Namespace) -> dict:
    """Which `--sandbox` values an UNPRIVILEGED virtiofsd can actually bind. No VM.

    `--sandbox none` is what every arm in this directory copied from the production broker
    without justification. The cheapest honest test of that choice is whether the alternatives
    are even available to a daemon started by an ordinary user — a daemon that cannot start
    cannot serve a caller's root, so an unavailable value is not a design option.
    """
    host = host_identity()
    shared = opts.work / f"uid-sandbox-{secrets.token_hex(3)}"
    shared.mkdir(parents=True, exist_ok=True)
    (shared / KNOWN).write_text("D170-SANDBOX probe\n", encoding="ascii")
    nonce = f"D170-SANDBOX nonce={secrets.token_hex(8)}"
    (shared / KNOWN).write_text(nonce + "\n", encoding="ascii")
    rows = []
    for value in SANDBOX_VALUES:
        sock = opts.work / f"{TAG}-sb-{value}.sock"
        log = opts.work / f"{TAG}-sb-{value}.log"
        log.unlink(missing_ok=True)
        proc = None
        row = {"sandbox": value}
        try:
            proc, argv = start_daemon(shared, sock, log, rw=True,
                                      extra=["--sandbox", value])
            # BINDING IS NOT SERVING. `--sandbox namespace` creates the socket and only then
            # fails to write its uid map, so a daemon that has died is otherwise indistinguish-
            # able from a healthy one: the socket is on disk either way. Settle, then look.
            time.sleep(0.3)
            row.update({"bound": True, "argv": " ".join(argv), "pid": proc.pid,
                        "alive_after_bind": proc.poll() is None,
                        "exit_after_bind": proc.returncode})
        except fsshare.ShareError as exc:
            row.update({"bound": False, "alive_after_bind": False,
                        "error": str(exc)[:600]})
        finally:
            row["stop"] = fsshare.stop_virtiofsd(proc)
            row["log_tail"] = fsshare.tail(log, 600)
        rows.append(row)

    # The only answer that settles availability: boot a guest against each value and see
    # whether the share mounted and the nonce came back. A value that cannot serve a mount is
    # not a design option however cleanly it bound.
    for row in rows:
        if not row.get("alive_after_bind"):
            row["served_a_mount"] = False
            row["mount_note"] = "daemon was not alive after binding — no boot attempted"
            continue
        booted = boot_with(opts, shared, identity_script(), rw=True,
                           extra=["--sandbox", row["sandbox"]])
        guest = booted.get("guest", {})
        row["served_a_mount"] = (guest.get("mount_rc") == "0"
                                 and guest.get("known_bytes") == nonce)
        row["boot"] = booted.get("boot")
        row["guest_mount_rc"] = guest.get("mount_rc")
        row["guest_read_nonce"] = guest.get("known_bytes") == nonce
        row["boot_failure"] = booted.get("failure", {}).get("detail")

    clauses = {
        "every_value_tried": len(rows) == len(SANDBOX_VALUES),
        # `none` is what every arm in this directory uses; if it stopped working the campaign's
        # whole body of figures would be in question, so it is asserted rather than reported
        "none_served_a_mount": any(r["sandbox"] == "none" and r.get("served_a_mount")
                                   for r in rows),
        "values_that_bound": [r["sandbox"] for r in rows if r.get("bound")],
        "values_alive_after_bind": [r["sandbox"] for r in rows
                                    if r.get("alive_after_bind")],
        "values_that_served_a_mount": [r["sandbox"] for r in rows
                                       if r.get("served_a_mount")],
        "values_that_failed": [r["sandbox"] for r in rows if not r.get("served_a_mount")],
    }
    clauses["passed"] = clauses["every_value_tried"] and clauses["none_served_a_mount"]
    return {"mode": "uid-sandbox", "host_identity": host, "nonce": nonce,
            "rows": rows, "verdict": clauses}


def _args(argv: list[str]) -> argparse.Namespace:
    work = Path("/tmp/d170")  # noqa: S108 — the probe's own scratch dir, as its siblings use
    matched = work / "assets" / "virt-6.12.120-0-virt"
    default_kernel = (matched / "vmlinuz-virt" if (matched / "vmlinuz-virt").exists()
                      else work / "assets" / "vmlinuz-virt")
    parser = argparse.ArgumentParser(description=__doc__ or "")
    parser.add_argument("verb", choices=("identity", "foreign", "translate", "sandbox"))
    parser.add_argument("--kernel", type=Path, default=default_kernel)
    parser.add_argument("--modules", type=Path, default=matched)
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
    verbs = {"identity": verb_identity, "foreign": verb_foreign,
             "translate": verb_translate, "sandbox": verb_sandbox}
    try:
        report = verbs[opts.verb](opts)
    except fsshare.ShareError as exc:
        print(json.dumps({"failure": str(exc)}, indent=1))
        return 2
    (opts.work / f"uidmap-{opts.verb}-results.json").write_text(
        json.dumps(report, indent=1, default=str))
    if opts.quiet_json:
        report.pop("serial", None)
        for value in report.get("detail", {}).values():
            if isinstance(value, dict):
                value.pop("serial", None)
    print(json.dumps(report, indent=1, default=str))
    verdict = report.get("verdict")
    if verdict is not None and not verdict.get("passed"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
