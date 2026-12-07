"""D170 gap-1 PROBE — can a caller's granted root be shared into the guest with virtiofsd?

NOT A LIVE PATH. Nothing in the engine imports this file, and nothing should — the same
promise its neighbour `probe.py` makes. It answers the one question phase 1 left open and
listed first among what it deliberately did not do: "it does not mount the caller's granted
roots". A real per-call VM arm has to put the caller's roots inside the guest; if that cannot
be done, or costs more than the boot itself, the design stops here.

It reuses `probe.py` rather than copying it: the cpio writer, the initramfs builder, the
cloud-hypervisor command line and the statistics are phase 1's, so the cost figures here are
comparable with the ones in `README.md` and phase 1's numbers are not disturbed.

Two things make the share work, and both are findings rather than choices:

  * `virtiofsd` lives at `/usr/local/bin/virtiofsd` on this host. The production prior art in
    `deploy/desktop-broker/shares.py` calls `/usr/libexec/virtiofsd`, which does NOT exist
    here; the flags it passes (`--sandbox none --cache auto --announce-submounts`, plus
    `--readonly`) are copied as they are, since that invocation is in production use.
  * The device is declared ON THE BOOT COMMAND LINE (`--fs tag=...,socket=...`), not
    hot-plugged with `ch-remote add-fs` the way the broker does it. The broker hot-plugs
    because its VM is long-lived; a per-call VM knows its shares before it boots. Boot-time
    declaration needs no API socket and no settle delay. It does need the guest memory to be
    shareable (`--memory size=...,shared=on`), which every vhost-user device requires.

Verbs (`--help` for the arguments of each):

    share   one guest, one shared directory: the guest mounts it, reads a known file's exact
            bytes and writes a new file; then the HOST checks the written file. `--readonly`
            serves the same directory read-only and expects the write to be refused.
    cost    the per-call cost a share adds, N boots per arm, median/p90, against phase 1's
            own no-share arm as the control.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import probe  # noqa: E402  — sibling probe: Cpio, build_image, ch_cmd, stats, _run

VIRTIOFSD = Path("/usr/local/bin/virtiofsd")
BROKER_VIRTIOFSD = Path("/usr/libexec/virtiofsd")   # the production path; checked, not assumed
TAG = "d170share"
GUEST_MOUNT = "/share"
KNOWN = "known.txt"
WRITTEN = "guest-wrote.txt"
SOCKET_WAIT_S = 10.0
PY_GUEST = "/usr/local/bin/python3.12"

#: Where a util's main.py is looked for when --util-main is not given. The workload both the
#: share arms and the control arm run is phase 1's: that util, against a payload in the image.
UTIL_CANDIDATES = (
    "/home/mark/.local/share/routine-scheduler-libraries/utils/json/main.py",
    "/home/mark/.local/share/routine-scheduler-libraries/utils/token-count/main.py",
)


class ShareError(RuntimeError):
    """The share could not be set up or proven — carries what failed, with the evidence."""


def resolve_virtiofsd() -> dict:
    """Which virtiofsd this host actually has. The difference from the broker is recorded."""
    return {"used": str(VIRTIOFSD), "exists": VIRTIOFSD.exists(),
            "broker_path": str(BROKER_VIRTIOFSD), "broker_path_exists":
                BROKER_VIRTIOFSD.exists()}


def resolve_util_main(given: Path | None) -> Path:
    if given is not None:
        if not given.is_file():
            raise ShareError(f"--util-main {given} is not a file")
        return given
    for candidate in UTIL_CANDIDATES:
        if Path(candidate).is_file():
            return Path(candidate)
    raise ShareError("no util main.py found; pass --util-main (tried: "
                      + ", ".join(UTIL_CANDIDATES) + ")")


# --- the shared directory -----------------------------------------------------------------

def make_shared_dir(work: Path) -> tuple[Path, str]:
    """A fresh directory holding one known file, and that file's exact single-line content.

    The content carries a nonce so the bytes the guest prints cannot be anything the host put
    there earlier or the serial console echoed by accident.
    """
    shared = work / f"share-{secrets.token_hex(4)}"
    shared.mkdir(parents=True)
    content = f"D170-GAP1-KNOWN nonce={secrets.token_hex(8)} bytes=exact"
    (shared / KNOWN).write_text(content + "\n", encoding="ascii")
    return shared, content


# --- the guest's virtiofs modules ---------------------------------------------------------

def append_modules(image: Path, modules: Path) -> dict:
    """Append a second cpio archive carrying fuse.ko and virtiofs.ko to `image`.

    phase 1's `vmlinuz-virt` has neither virtiofs nor fuse built in — /proc/filesystems inside
    the guest lists neither, and `mount -t virtiofs` answers "No such device". Alpine ships
    both as MODULES, so the guest must carry them. They are APPENDED rather than built in,
    because Linux accepts concatenated initramfs archives: phase 1's image builder stays
    exactly as it is, and the measured image differs from phase 1's only by these two files.

    The modules are gzipped in the package and decompressed here: busybox's insmod cannot be
    relied on to read a compressed module.
    """
    added = {}
    cpio = probe.Cpio()
    cpio.add_dirs("lib/mod")
    for name in ("fuse.ko.gz", "virtiofs.ko.gz"):
        src = modules / name
        if not src.is_file():
            raise ShareError(f"module {src} is missing — run scripts/unpack-apk.py first")
        import gzip
        data = gzip.decompress(src.read_bytes())
        cpio.add_file(f"lib/mod/{name[:-3]}", data, 0o644)
        added[name[:-3]] = len(data)
    blob = cpio.finish()
    with image.open("ab") as fh:
        fh.write(blob)
    return {"appended_bytes": len(blob), "modules": added,
            "image_bytes": image.stat().st_size}


MODPROBE = "\n".join([  # noqa: FLY002 — one line per guest command stays readable and diffable
    "/bin/busybox insmod /lib/mod/fuse.ko",
    '/bin/busybox echo "D170_INSMOD_FUSE_RC=$?"',
    "/bin/busybox insmod /lib/mod/virtiofs.ko",
    '/bin/busybox echo "D170_INSMOD_VIRTIOFS_RC=$?"',
])


# --- virtiofsd ----------------------------------------------------------------------------

def start_virtiofsd(shared: Path, sock: Path, log: Path, *, rw: bool) -> subprocess.Popen:
    """Serve `shared` on `sock`, exactly as the production broker starts it.

    Returns once the socket exists; raises ShareError with the daemon's own log if it dies or
    never binds.
    """
    sock.unlink(missing_ok=True)
    argv = [str(VIRTIOFSD), "--shared-dir", str(shared), "--socket-path", str(sock),
            "--sandbox", "none", "--cache", "auto", "--announce-submounts"]
    if not rw:
        argv.append("--readonly")
    handle = log.open("ab")
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=handle, stderr=handle,
                            start_new_session=True)
    deadline = time.monotonic() + SOCKET_WAIT_S
    while not sock.exists():
        if proc.poll() is not None:
            raise ShareError(f"virtiofsd exited {proc.returncode} before binding {sock}\n"
                              f"argv: {' '.join(argv)}\nlog: {tail(log)}")
        if time.monotonic() > deadline:
            stop_virtiofsd(proc)
            raise ShareError(f"virtiofsd did not bind {sock} within {SOCKET_WAIT_S}s\n"
                              f"argv: {' '.join(argv)}\nlog: {tail(log)}")
        time.sleep(0.02)
    return proc


def stop_virtiofsd(proc: subprocess.Popen | None) -> dict:
    """Terminate the daemon and PROVE from /proc that the pid is gone (ps may be absent)."""
    if proc is None:
        return {"stopped": None}
    pid = proc.pid
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                pass
    return {"pid": pid, "exit": proc.returncode,
            "proc_entry_gone": not Path(f"/proc/{pid}").exists()}


def tail(path: Path, limit: int = 800) -> str:
    try:
        return path.read_text(errors="replace")[-limit:]
    except OSError as exc:
        return f"<no log: {exc}>"


# --- the guest side -----------------------------------------------------------------------

def guest_script(*, write_text: str, with_python: bool, payload_path: str) -> str:
    """The guest's init body: mount the share, read the known file, write a file, report.

    Every step prints its own return code, because a shell that keeps going after a failed
    mount would otherwise read as a clean run. No braces: probe.INIT is a format string.
    """
    lines = [
        MODPROBE,
        "/bin/busybox mkdir -p " + GUEST_MOUNT,
        f"/bin/busybox mount -t virtiofs {TAG} {GUEST_MOUNT}",
        "MRC=$?",
        '/bin/busybox echo "D170_MOUNT_RC=$MRC"',
        "/bin/busybox grep virtiofs /proc/mounts",
        '/bin/busybox echo "D170_READ_BEGIN"',
        f"/bin/busybox cat {GUEST_MOUNT}/{KNOWN}",
        "RRC=$?",
        '/bin/busybox echo "D170_READ_END"',
        '/bin/busybox echo "D170_READ_RC=$RRC"',
        f'/bin/busybox echo "{write_text}" > {GUEST_MOUNT}/{WRITTEN}',
        "WRC=$?",
        '/bin/busybox echo "D170_WRITE_RC=$WRC"',
        f"/bin/busybox ls -l {GUEST_MOUNT}",
        "/bin/busybox sync",
    ]
    if with_python:
        lines.append(f"{PY_GUEST} /util/main.py get {payload_path} name")
    return "\n".join(lines)


#: gap 2's own files, both inside the share: the util's INPUT and where its stdout lands.
CALL_IN = "call-input.json"
CALL_OUT = "call-stdout.txt"
CALL_ERR = "call-stderr.txt"
#: gap 3 — the rest of a call's RESULT, as files in the share rather than serial-console lines.
CALL_RC = "call-rc"                 # the util's exit status, as data
CALL_BIG = "call-big-stdout.txt"    # an observation-sized payload, written in the guest
CALL_BYTES = "call-bytes"           # what the guest believes it wrote (truncation check)
CALL_FAIL_RC = "call-fail-rc"       # a FAILING util's exit status — the case that needs it most
CALL_FAIL_ERR = "call-fail-stderr.txt"
CALL_DONE = "call-done"             # written last, after sync: the three above are complete
#: gap 4 — a secret the util NEEDS, delivered per call rather than baked into the image.
CRED_IN = "call-secret.env"       # the host writes it here, in the per-call share only
CRED_OUT = "call-secret-digest.json"   # what the util printed: a digest, never the value
CRED_SCAN = "call-secret-scan.json"    # which D170_* names the util could see at all
CRED_RC = "call-secret-rc"
CRED_DONE = "call-secret-done"


def call_script(*, with_modules: bool = True) -> str:
    """Gap 2's guest init: mount the share, run the util against a file IN THE SHARE, and
    leave its stdout there for the host.

    The difference from `guest_script` is the whole point of gap 2. Phase 1 ran a util in the
    guest against a payload BAKED INTO THE IMAGE, which proves the interpreter works and
    nothing about a caller's data; gap 1 proved a caller's directory can be read and written
    through virtiofs, with no util involved. Here both halves meet: the input the util parses
    and the output the caller gets back BOTH travel through the share, so the image carries no
    call-specific bytes at all — which is what a per-call path needs, since an image rebuilt
    per call would pay phase 1's whole build cost again.
    """
    lines = [MODPROBE] if with_modules else []
    lines += [
        "/bin/busybox mkdir -p " + GUEST_MOUNT,
        f"/bin/busybox mount -t virtiofs {TAG} {GUEST_MOUNT}",
        "MRC=$?",
        '/bin/busybox echo "D170_MOUNT_RC=$MRC"',
        # the util reads its argument from the share and writes its answer back into it
        (f"{PY_GUEST} /util/main.py get {GUEST_MOUNT}/{CALL_IN} name"
         f" > {GUEST_MOUNT}/{CALL_OUT} 2> {GUEST_MOUNT}/{CALL_ERR}"),
        "URC=$?",
        '/bin/busybox echo "D170_UTIL_RC=$URC"',
        # echoed as well, so a share that silently dropped the write is distinguishable from a
        # util that printed nothing
        '/bin/busybox echo "D170_UTIL_STDOUT_BEGIN"',
        f"/bin/busybox cat {GUEST_MOUNT}/{CALL_OUT}",
        '/bin/busybox echo "D170_UTIL_STDOUT_END"',
        f"/bin/busybox ls -l {GUEST_MOUNT}",
        "/bin/busybox sync",
    ]
    return "\n".join(lines)


def secret_script(*, with_modules: bool = True) -> str:
    """Gap 4's guest init: a util that NEEDS a secret gets it for THIS call, and nothing else.

    The credential-visibility class is the operator's own reason for choosing per-call micro-VMs
    over the jail ("dissolves the credential-visibility class structurally"): a jail shares the
    host's environment, so every util a run calls can read every secret that run holds. A
    per-call guest can do better only if the secret travels per call — which means it must not
    be baked into the image (an image is built once and reused, and phase 1 measured that
    rebuilding per call pays the whole build cost again), must not ride the host command line
    (`ch_cmd` is visible in `/proc` to anything that can read it), and must not reach the serial
    console (the host keeps its last 4,000 chars in the report, and a report is written to disk).

    So the secret arrives the same way the call's input already does: as a file in the per-call
    share, which exists for this call and is removed with it. The guest reads it into the
    environment and runs the util; the util prints a DIGEST, never the value. Two runs, because
    there are two questions:
      · `digest` — the declared secret is actually readable by the util, and the digest matches
        what the host wrote (so delivery is proven by content, not by the file existing);
      · `scan` — which `D170_*` names the util could see AT ALL. The host puts a second,
        UNDECLARED name in its own environment and not in the share, so a guest that leaked the
        host environment would list it. That is the selectivity half, and it is the one a jail
        fails.

    The value is never echoed to the console: `set -a` sourcing keeps it out of the process
    arguments too, so the only place it exists in the guest is the util's own environment.
    """
    lines = [MODPROBE] if with_modules else []
    lines += [
        "/bin/busybox mkdir -p " + GUEST_MOUNT,
        f"/bin/busybox mount -t virtiofs {TAG} {GUEST_MOUNT}",
        "MRC=$?",
        '/bin/busybox echo "D170_MOUNT_RC=$MRC"',
        # sourced with `set -a` so the name is EXPORTED without ever appearing as an argument
        f"set -a; . {GUEST_MOUNT}/{CRED_IN}; set +a",
        '/bin/busybox echo "D170_SECRET_SOURCED_RC=$?"',
        # the util reads it from its environment, exactly as a real util does
        f"{PY_GUEST} /util/main.py digest > {GUEST_MOUNT}/{CRED_OUT} 2>&1",
        "SRC=$?",
        f'/bin/busybox echo "$SRC" > {GUEST_MOUNT}/{CRED_RC}',
        '/bin/busybox echo "D170_SECRET_UTIL_RC=$SRC"',
        f"{PY_GUEST} /util/main.py scan > {GUEST_MOUNT}/{CRED_SCAN} 2>&1",
        '/bin/busybox echo "D170_SCAN_RC=$?"',
        # deliberately NOT `cat`ting the secret or the env: the console is a recorded channel
        f"/bin/busybox ls -l {GUEST_MOUNT}",
        "/bin/busybox sync",
        f"/bin/busybox touch {GUEST_MOUNT}/{CRED_DONE}",
        "/bin/busybox sync",
    ]
    return "\n".join(lines)


def result_script(*, bytes_wanted: int, with_modules: bool = True) -> str:
    """Gap 3's guest init: the util's WHOLE RESULT comes back through the share — the exit code
    as a file, not a serial-console line, and a stdout far larger than that console can carry.

    What gap 2 left open, in its own words: "the exit code travels on the serial console, not
    through the share, and nothing here proves a large stdout (an observation-sized payload)
    survives the share". Both matter for a per-call path, and for the same reason: the serial
    console is a DEBUG channel. It is lossy under pressure, the host reads it as one capped
    string (`report["serial"]` keeps the last 4,000 chars), and a `console=` line is shared with
    every kernel message the guest emits — so a util whose stdout is an observation payload, or
    whose exit code is the thing a caller must branch on, cannot be served by it. A file in the
    share has none of those properties: it is the same object the caller already reads its
    OUTPUT from, and its size is bounded by the filesystem rather than by a ring buffer.

    So the guest writes three files beside its stdout:
      · `call-rc` — the util's exit status, as data;
      · `call-bytes` — how many bytes the guest believes it wrote, so a TRUNCATED write is
        distinguishable from a util that printed less than asked (the host compares both);
      · `call-done` — written LAST, after `sync`, so a host that finds it knows the three above
        are complete rather than mid-write. Without it a crashed guest and a finished one look
        the same from the share.

    The payload is generated IN THE GUEST (`--result-bytes`), not copied in, because the point
    is what survives travelling OUT: a file the host wrote and the host read back would prove
    the share works, which gap 1 already did.
    """
    lines = [MODPROBE] if with_modules else []
    lines += [
        "/bin/busybox mkdir -p " + GUEST_MOUNT,
        f"/bin/busybox mount -t virtiofs {TAG} {GUEST_MOUNT}",
        "MRC=$?",
        '/bin/busybox echo "D170_MOUNT_RC=$MRC"',
        # A REAL util call first — the same `json get` gap 2 measured, same input file — so this
        # arm is a superset of that one rather than a different experiment.
        (f"{PY_GUEST} /util/main.py get {GUEST_MOUNT}/{CALL_IN} name"
         f" > {GUEST_MOUNT}/{CALL_OUT} 2> {GUEST_MOUNT}/{CALL_ERR}"),
        "URC=$?",
        f'/bin/busybox echo "$URC" > {GUEST_MOUNT}/{CALL_RC}',
        '/bin/busybox echo "D170_UTIL_RC=$URC"',
        # ...then the LARGE payload, generated IN THE GUEST and written through the share.
        # Written by the guest's own interpreter rather than a busybox pipeline: measured
        # 2026-12-06, `dd if=/dev/zero | tr` produced ZERO bytes here, because this initramfs
        # mounts no devtmpfs and so has no /dev/zero — and a pipeline whose head silently fails
        # still exits 0 through the pipe, which is exactly the shape that would have reported a
        # working share as a broken one. The interpreter is the same one that ran the util, so
        # this adds no dependency the arm did not already have.
        (f'{PY_GUEST} -c "import sys;'
         f"open(sys.argv[1],'w').write('x'*{bytes_wanted})\""
         f" {GUEST_MOUNT}/{CALL_BIG}"),
        "BRC=$?",
        '/bin/busybox echo "D170_BIG_RC=$BRC"',
        f"/bin/busybox wc -c < {GUEST_MOUNT}/{CALL_BIG} > {GUEST_MOUNT}/{CALL_BYTES}",
        # a non-zero exit from a util, also as data — so "the code came back" is not proven
        # only for the success case, which is the case that needs it least
        (f"{PY_GUEST} /util/main.py get {GUEST_MOUNT}/no-such-file.json name"
         f" > /dev/null 2> {GUEST_MOUNT}/{CALL_FAIL_ERR}; "
         f"/bin/busybox echo $? > {GUEST_MOUNT}/{CALL_FAIL_RC}"),
        "/bin/busybox sync",
        f"/bin/busybox echo done > {GUEST_MOUNT}/{CALL_DONE}",
        "/bin/busybox sync",
        f"/bin/busybox ls -l {GUEST_MOUNT}",
    ]
    return "\n".join(lines)


def control_script(*, payload_path: str) -> str:
    """The no-share control: phase 1's own VM workload, nothing added."""
    return f"{PY_GUEST} /util/main.py get {payload_path} name"


def ch_cmd(kernel: Path, image: Path, memory: str, sock: Path | None, *,
           quiet: bool = True) -> list[str]:
    """Phase 1's command line, plus the boot-time virtio-fs device when a socket is given.

    A `--fs` device is vhost-user, and cloud-hypervisor validates its configuration before it
    boots anything: without shareable guest memory it exits at once with
    `VhostUserRequiresSharedMemory` ("Using vhost-user requires using shared memory or huge
    pages"). So `shared=on` is added HERE rather than by each caller, where the two verbs
    could drift apart — which is exactly how this was first measured as a failure.
    """
    if sock is not None and "shared=on" not in memory:
        memory = f"{memory},shared=on"
    cmd = probe.ch_cmd(kernel, image, memory, quiet=quiet)
    if sock is not None:
        cmd += ["--fs", f"tag={TAG},socket={sock}"]
    return cmd


# --- verbs --------------------------------------------------------------------------------

def parse_serial(out: str) -> dict:
    """What the guest said about its own share, pulled out of the serial log."""
    read_lines: list[str] = []
    inside = False
    found: dict = {"mount_rc": None, "read_rc": None, "write_rc": None,
                   "mounts_virtiofs": None, "read_text": None}
    for raw in out.splitlines():
        line = raw.strip()
        if line.startswith("D170_MOUNT_RC="):
            found["mount_rc"] = line.split("=", 1)[1]
        elif line.startswith("D170_INSMOD_FUSE_RC="):
            found["insmod_fuse_rc"] = line.split("=", 1)[1]
        elif line.startswith("D170_INSMOD_VIRTIOFS_RC="):
            found["insmod_virtiofs_rc"] = line.split("=", 1)[1]
        elif line.startswith("D170_READ_RC="):
            found["read_rc"] = line.split("=", 1)[1]
        elif line.startswith("D170_WRITE_RC="):
            found["write_rc"] = line.split("=", 1)[1]
        elif line.startswith("D170_UTIL_RC="):
            found["util_rc"] = line.split("=", 1)[1]
        elif line == "D170_UTIL_STDOUT_BEGIN":
            inside = True
        elif line == "D170_UTIL_STDOUT_END":
            inside = False
        elif line == "D170_READ_BEGIN":
            inside = True
        elif line == "D170_READ_END":
            inside = False
        elif inside:
            read_lines.append(line)
        elif "virtiofs" in line and GUEST_MOUNT in line:
            found["mounts_virtiofs"] = line
    found["read_text"] = "\n".join(read_lines)
    return found


def verb_share(opts: argparse.Namespace) -> dict:
    """One guest, one share: guest reads the known file and writes a new one; host checks."""
    rw = not opts.readonly
    util_main = resolve_util_main(opts.util_main)
    opts.work.mkdir(parents=True, exist_ok=True)
    shared, known_content = make_shared_dir(opts.work)
    marker = f"D170-GUEST-WROTE nonce={secrets.token_hex(8)}"
    payload = json.dumps({"name": "d170", "k": [1, 2, 3]}).encode() + b"\n"

    image = opts.work / ("initramfs-share.cpio" if rw else "initramfs-share-ro.cpio")
    built = probe.build_image(opts.rootfs_tar, util_main, payload,
                              guest_script(write_text=marker, with_python=False,
                                           payload_path=probe.GUEST_PAYLOAD), image)
    mods = None if opts.no_modules else append_modules(image, opts.modules)

    sock = opts.work / f"{TAG}.sock"
    log = opts.work / f"{TAG}.log"
    log.unlink(missing_ok=True)
    report: dict = {"mode": "read-write" if rw else "read-only", "virtiofsd":
                    resolve_virtiofsd(), "shared_dir": str(shared),
                    "known_file_content": known_content, "guest_marker": marker,
                    "image": built, "modules": mods, "kernel": str(opts.kernel),
                    "attach": "boot-time --fs (not ch-remote add-fs)"}
    proc = None
    try:
        proc = start_virtiofsd(shared, sock, log, rw=rw)
        report["virtiofsd_pid"] = proc.pid
        cmd = ch_cmd(opts.kernel, image, opts.memory, sock, quiet=False)
        report["ch_cmd"] = " ".join(cmd)
        wall, code, out, err = probe._run(cmd, timeout=opts.timeout)
        report["boot"] = {"wall_s": round(wall, 4), "exit": code}
        report["serial"] = out[-4000:]
        report["stderr_tail"] = err[-1200:]
        report["guest"] = parse_serial(out)
    except ShareError as exc:
        report["failure"] = {"stage": "virtiofsd-start", "detail": str(exc)}
    finally:
        report["virtiofsd_stop"] = stop_virtiofsd(proc)
        report["virtiofsd_log"] = tail(log)

    # --- the host's own check, after the guest powered off -------------------------------
    written = shared / WRITTEN
    host: dict = {"written_path": str(written), "exists": written.exists()}
    if written.exists():
        text = written.read_text(errors="replace")
        host["bytes"] = len(text.encode())
        host["content"] = text.rstrip("\n")
        host["content_matches_marker"] = text.rstrip("\n") == marker
    host["listing"] = sorted(p.name for p in shared.iterdir())
    host["known_file_unchanged"] = (shared / KNOWN).read_text() == known_content + "\n"
    report["host_check"] = host

    guest = report.get("guest", {})
    read_ok = (guest.get("read_text") or "").strip() == known_content
    if rw:
        report["verdict"] = {
            "mount_ok": guest.get("mount_rc") == "0",
            "guest_read_exact_bytes": read_ok,
            "guest_write_visible_on_host": bool(host.get("content_matches_marker")),
            "passed": guest.get("mount_rc") == "0" and read_ok
                      and bool(host.get("content_matches_marker")),
        }
    else:
        report["verdict"] = {
            "mount_ok": guest.get("mount_rc") == "0",
            "guest_read_exact_bytes": read_ok,
            "guest_write_refused": guest.get("write_rc") not in (None, "0"),
            "nothing_written_on_host": not written.exists(),
            "passed": guest.get("mount_rc") == "0" and read_ok
                      and guest.get("write_rc") not in (None, "0")
                      and not written.exists(),
        }
    return report


def verb_call(opts: argparse.Namespace) -> dict:
    """GAP 2: a real util call whose INPUT and OUTPUT both travel through the share.

    The host writes `call-input.json` carrying a nonce into the shared directory, boots one
    guest, and the guest's init runs the util against THAT file, redirecting stdout into the
    share. After power-off the host reads the answer back and compares it with what the same
    util prints under the host interpreter for the same bytes — so a guest that silently
    printed nothing, or echoed something the host put there earlier, cannot pass.
    """
    util_main = resolve_util_main(opts.util_main)
    opts.work.mkdir(parents=True, exist_ok=True)
    shared, known_content = make_shared_dir(opts.work)

    nonce = secrets.token_hex(8)
    payload = json.dumps({"name": f"d170-gap2-{nonce}", "k": [1, 2, 3]}).encode() + b"\n"
    (shared / CALL_IN).write_bytes(payload)

    # what the SAME util prints for the SAME bytes on the host — the answer the guest must match
    host_cmd = [PY_GUEST, str(util_main), "get", str(shared / CALL_IN), "name"]
    _hw, host_code, host_out, host_err = probe._run(host_cmd, timeout=60)

    # the image carries NO call-specific bytes: phase 1's baked payload is deliberately empty
    image = opts.work / "initramfs-call.cpio"
    built = probe.build_image(opts.rootfs_tar, util_main, b"",
                              call_script(with_modules=not opts.no_modules), image)
    mods = None if opts.no_modules else append_modules(image, opts.modules)

    sock = opts.work / f"{TAG}.sock"
    log = opts.work / f"{TAG}.log"
    log.unlink(missing_ok=True)
    report: dict = {"mode": "gap2-call", "virtiofsd": resolve_virtiofsd(),
                    "shared_dir": str(shared), "known_file_content": known_content,
                    "input_nonce": nonce, "input_bytes": len(payload),
                    "util_main": str(util_main), "image": built, "modules": mods,
                    "kernel": str(opts.kernel),
                    "host_control": {"exit": host_code, "stdout": host_out.strip(),
                                     "stderr_tail": host_err.strip()[-400:]}}
    proc = None
    try:
        proc = start_virtiofsd(shared, sock, log, rw=True)
        report["virtiofsd_pid"] = proc.pid
        cmd = ch_cmd(opts.kernel, image, opts.memory, sock, quiet=False)
        report["ch_cmd"] = " ".join(cmd)
        wall, code, out, err = probe._run(cmd, timeout=opts.timeout)
        report["boot"] = {"wall_s": round(wall, 4), "exit": code}
        report["serial"] = out[-4000:]
        report["stderr_tail"] = err[-1200:]
        report["guest"] = parse_serial(out)
    except ShareError as exc:
        report["failure"] = {"stage": "virtiofsd-start", "detail": str(exc)}
    finally:
        report["virtiofsd_stop"] = stop_virtiofsd(proc)
        report["virtiofsd_log"] = tail(log)

    # --- the host reads the util's answer back out of the share --------------------------
    out_path, err_path = shared / CALL_OUT, shared / CALL_ERR
    host: dict = {"stdout_path": str(out_path), "stdout_exists": out_path.exists(),
                  "listing": sorted(p.name for p in shared.iterdir())}
    if out_path.exists():
        host["stdout"] = out_path.read_text(errors="replace").strip()
    if err_path.exists():
        host["stderr_tail"] = err_path.read_text(errors="replace").strip()[-400:]
    report["host_check"] = host

    guest = report.get("guest", {})
    expected = host_out.strip()
    report["verdict"] = {
        "mount_ok": guest.get("mount_rc") == "0",
        "util_exited_zero_in_guest": guest.get("util_rc") == "0",
        "stdout_came_back_through_the_share": bool(host.get("stdout")),
        # the input was unique to this call, so this cannot be a stale or echoed answer
        "answer_matches_the_host_control": bool(expected) and host.get("stdout") == expected,
        "host_control_exit": host_code,
        "passed": (guest.get("mount_rc") == "0" and guest.get("util_rc") == "0"
                   and bool(expected) and host.get("stdout") == expected),
    }
    return report


def verb_secret(opts: argparse.Namespace) -> dict:
    """GAP 4: a util that NEEDS a secret gets THIS call's secret, and not the run's others.

    The three gaps before this one proved the mechanics of a per-call guest: it boots, it reads
    and writes the caller's directory, a util runs inside it on the caller's data, and the whole
    result comes back as data. None of them touched the reason the operator chose this over the
    jail — that a jail shares the host's environment, so every util a run calls can read every
    secret the run holds.

    Four things are checked, each built so it cannot pass by accident:
      · DELIVERY by content — the digest the util printed inside the guest equals the digest the
        host computed for the value it wrote. A file that arrived empty or truncated gives a
        different digest, so presence alone cannot pass this;
      · SELECTIVITY — the host sets a SECOND, undeclared `D170_*` name in its OWN environment
        and does not put it in the share. The util's `scan` lists what it can see; the undeclared
        name must be absent. This is the half a jail fails, and the probe is only meaningful
        because the host really does hold that name while the guest runs;
      · NO LEAK TO THE CONSOLE — the serial output is searched for the value itself. The guest
        sources the file with `set -a` rather than echoing it, so the value should appear nowhere
        in the 4,000-char tail the host records;
      · NO LEAK TO THE HOST COMMAND LINE — the assembled `ch_cmd` is searched too, since
        anything that can read `/proc` can read that.

    The secret is a fresh random value per call, so a stale file from an earlier arm cannot
    satisfy the digest check.
    """
    util_main = Path(__file__).resolve().parent / "secret_util.py"
    if not util_main.is_file():
        raise ShareError(f"gap 4 needs {util_main}")
    opts.work.mkdir(parents=True, exist_ok=True)
    shared, known_content = make_shared_dir(opts.work)

    secret = "d170-gap4-" + secrets.token_hex(16)
    digest = hashlib.sha256(secret.encode()).hexdigest()
    # the only place this call's secret exists outside the host process: its OWN share
    (shared / CRED_IN).write_text(f"D170_SECRET={secret}\n")
    (shared / CRED_IN).chmod(0o600)

    # a name the util did NOT declare, held by the HOST while the guest runs and deliberately
    # absent from the share — a guest that inherited the host environment would list it
    undeclared_value = "d170-undeclared-" + secrets.token_hex(8)
    host_env = dict(os.environ, D170_UNDECLARED_SECRET=undeclared_value)

    image = opts.work / "initramfs-secret.cpio"
    built = probe.build_image(opts.rootfs_tar, util_main, b"",
                              secret_script(with_modules=not opts.no_modules), image)
    mods = None if opts.no_modules else append_modules(image, opts.modules)

    sock = opts.work / f"{TAG}.sock"
    log = opts.work / f"{TAG}.log"
    log.unlink(missing_ok=True)
    report: dict = {"mode": "gap4-secret", "virtiofsd": resolve_virtiofsd(),
                    "shared_dir": str(shared), "known_file_content": known_content,
                    "secret_len": len(secret), "secret_sha256": digest,
                    "declared_name": "D170_SECRET",
                    "undeclared_name_held_by_host": "D170_UNDECLARED_SECRET",
                    "util_main": str(util_main), "image": built, "modules": mods,
                    "kernel": str(opts.kernel)}
    proc = None
    try:
        proc = start_virtiofsd(shared, sock, log, rw=True)
        report["virtiofsd_pid"] = proc.pid
        cmd = ch_cmd(opts.kernel, image, opts.memory, sock, quiet=False)
        report["ch_cmd"] = " ".join(cmd)
        wall, code, out, err = probe._run(cmd, timeout=opts.timeout, env=host_env)
        report["boot"] = {"wall_s": round(wall, 4), "exit": code}
        report["serial"] = out[-4000:]
        report["serial_chars"] = len(out)
        report["stderr_tail"] = err[-1200:]
        report["guest"] = parse_serial(out)
        report["_serial_full"] = out
        report["_stderr_full"] = err
    except ShareError as exc:
        report["failure"] = {"stage": "virtiofsd-start", "detail": str(exc)}
    finally:
        report["virtiofsd_stop"] = stop_virtiofsd(proc)
        report["virtiofsd_log"] = tail(log)

    def _json(name: str) -> dict | None:
        p = shared / name
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(errors="replace"))
        except ValueError:
            return {"unparsed": p.read_text(errors="replace")[:400]}

    said = _json(CRED_OUT) or {}
    scan = _json(CRED_SCAN) or {}
    rc_path = shared / CRED_RC
    report["host_check"] = {
        "listing": sorted(p.name for p in shared.iterdir()),
        "done_marker": (shared / CRED_DONE).exists(),
        "util_rc_file": rc_path.read_text().strip() if rc_path.exists() else None,
        "util_said": said, "util_scan": scan}

    serial_all = report.pop("_serial_full", "")
    stderr_all = report.pop("_stderr_full", "")
    guest = report.get("guest", {})
    visible = scan.get("visible") or []
    report["verdict"] = {
        "mount_ok": guest.get("mount_rc") == "0",
        "util_succeeded": report["host_check"]["util_rc_file"] == "0",
        # delivery, by CONTENT rather than by the file being there
        "digest_matches_host": said.get("sha256") == digest,
        "length_matches_host": said.get("len") == len(secret),
        # selectivity: the declared name reached it, the undeclared one did not
        "declared_present_in_guest": scan.get("declared_present") is True,
        "undeclared_absent_in_guest": "D170_UNDECLARED_SECRET" not in visible
                                      and not scan.get("undeclared"),
        # and no channel the host records carries the value
        "value_absent_from_serial": secret not in serial_all,
        "value_absent_from_stderr": secret not in stderr_all,
        "value_absent_from_host_cmdline": secret not in report.get("ch_cmd", ""),
        "done_marker": report["host_check"]["done_marker"]}
    report["passed"] = all(report["verdict"].values())
    return report


def verb_result(opts: argparse.Namespace) -> dict:
    """GAP 3: the whole RESULT of a call comes back through the share — exit code included, and
    a stdout far larger than the serial console can carry.

    Gap 2 proved a util runs in the guest on the caller's data and its stdout returns as a file.
    What it explicitly did not answer is the rest of a call's result: the exit code rode the
    serial console, and no payload bigger than that console's capped tail had been tried. A
    per-call path needs both as DATA — a caller branches on the code, and an observation-sized
    stdout is the ordinary case, not the exotic one.

    Four things are checked, and each is constructed so it cannot pass by accident:
      · the SUCCESS code arrives as a file and agrees with the serial line (so the file is not
        merely present — it says the same thing the old channel did);
      · a FAILING util's non-zero code arrives too, which is the case the serial channel was
        least trustworthy for and the one a caller most needs;
      · a large stdout survives, compared BOTH by length and by content against what the guest
        said it wrote, so a share that truncated is distinguishable from a util that printed
        less;
      · `call-done` exists, which means the writes above completed rather than being caught
        mid-flight by power-off.
    """
    util_main = resolve_util_main(opts.util_main)
    opts.work.mkdir(parents=True, exist_ok=True)
    shared, known_content = make_shared_dir(opts.work)

    nonce = secrets.token_hex(8)
    payload = json.dumps({"name": f"d170-gap3-{nonce}", "k": [1, 2, 3]}).encode() + b"\n"
    (shared / CALL_IN).write_bytes(payload)

    host_cmd = [PY_GUEST, str(util_main), "get", str(shared / CALL_IN), "name"]
    _hw, host_code, host_out, host_err = probe._run(host_cmd, timeout=60)

    wanted = int(opts.result_bytes)
    image = opts.work / "initramfs-result.cpio"
    built = probe.build_image(opts.rootfs_tar, util_main, b"",
                              result_script(bytes_wanted=wanted,
                                            with_modules=not opts.no_modules), image)
    mods = None if opts.no_modules else append_modules(image, opts.modules)

    sock = opts.work / f"{TAG}.sock"
    log = opts.work / f"{TAG}.log"
    log.unlink(missing_ok=True)
    report: dict = {"mode": "gap3-result", "virtiofsd": resolve_virtiofsd(),
                    "shared_dir": str(shared), "known_file_content": known_content,
                    "input_nonce": nonce, "input_bytes": len(payload),
                    "result_bytes_requested": wanted,
                    "util_main": str(util_main), "image": built, "modules": mods,
                    "kernel": str(opts.kernel),
                    "host_control": {"exit": host_code, "stdout": host_out.strip(),
                                     "stderr_tail": host_err.strip()[-400:]}}
    proc = None
    try:
        proc = start_virtiofsd(shared, sock, log, rw=True)
        report["virtiofsd_pid"] = proc.pid
        cmd = ch_cmd(opts.kernel, image, opts.memory, sock, quiet=False)
        report["ch_cmd"] = " ".join(cmd)
        wall, code, out, err = probe._run(cmd, timeout=opts.timeout)
        report["boot"] = {"wall_s": round(wall, 4), "exit": code}
        report["serial"] = out[-4000:]
        report["serial_chars"] = len(out)
        report["stderr_tail"] = err[-1200:]
        report["guest"] = parse_serial(out)
    except ShareError as exc:
        report["failure"] = {"stage": "virtiofsd-start", "detail": str(exc)}
    finally:
        report["virtiofsd_stop"] = stop_virtiofsd(proc)
        report["virtiofsd_log"] = tail(log)

    def _text(name: str) -> str | None:
        p = shared / name
        return p.read_text(errors="replace").strip() if p.exists() else None

    big = shared / CALL_BIG
    big_size = big.stat().st_size if big.exists() else 0
    claimed = _text(CALL_BYTES)
    host: dict = {"listing": sorted(p.name for p in shared.iterdir()),
                  "done_marker": (shared / CALL_DONE).exists(),
                  "rc_file": _text(CALL_RC), "stdout": _text(CALL_OUT),
                  "stderr_tail": (_text(CALL_ERR) or "")[-400:],
                  "fail_rc_file": _text(CALL_FAIL_RC),
                  "fail_stderr_tail": (_text(CALL_FAIL_ERR) or "")[-400:],
                  "big_bytes_on_host": big_size, "big_bytes_claimed_by_guest": claimed}
    if big.exists():
        # content, not just length: a share that zero-filled or truncated the tail would still
        # have the right size if only `wc -c` were trusted
        data = big.read_bytes()
        host["big_all_expected_byte"] = set(data) == {ord("x")} if data else False
        host["big_head"] = data[:16].decode(errors="replace")
    report["host_check"] = host

    guest = report.get("guest", {})
    expected = host_out.strip()
    claimed_int = int(claimed) if (claimed or "").isdigit() else None
    report["verdict"] = {
        "mount_ok": guest.get("mount_rc") == "0",
        # the gap-2 property, re-proven here so this arm is a superset
        "answer_matches_the_host_control": bool(expected) and host["stdout"] == expected,
        # gap 3's own four
        "exit_code_came_back_as_data": host["rc_file"] == "0",
        "exit_code_file_agrees_with_the_serial_line": (
            host["rc_file"] is not None and host["rc_file"] == guest.get("util_rc")),
        "a_failing_utils_code_came_back_too": (
            (host["fail_rc_file"] or "").isdigit() and int(host["fail_rc_file"]) != 0),
        "large_stdout_survived_the_share": (
            big_size >= wanted and claimed_int == big_size
            and bool(host.get("big_all_expected_byte"))),
        "writes_completed_before_power_off": host["done_marker"],
        # and the reason this needed the share at all: the payload dwarfs the console's tail
        "payload_exceeds_the_serial_tail": big_size > 4000,
        "passed": (guest.get("mount_rc") == "0"
                   and bool(expected) and host["stdout"] == expected
                   and host["rc_file"] == "0"
                   and host["rc_file"] == guest.get("util_rc")
                   and (host["fail_rc_file"] or "").isdigit()
                   and int(host["fail_rc_file"] or 0) != 0
                   and big_size >= wanted and claimed_int == big_size
                   and bool(host.get("big_all_expected_byte"))
                   and host["done_marker"]),
    }
    return report


def verb_info(opts: argparse.Namespace) -> dict:
    """Boot once and ask the GUEST what it can do: its kernel version, the filesystems it
    knows, and whether any modules came with it.

    `mount -t virtiofs` answering "No such device" has two possible causes — the device did
    not arrive, or the kernel cannot speak virtiofs. /proc/filesystems and the PCI listing
    separate them, and `uname -r` names the module tree a fix would have to come from.
    """
    util_main = resolve_util_main(opts.util_main)
    opts.work.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"name": "d170"}).encode() + b"\n"
    workload = "\n".join([  # noqa: FLY002 — one line per guest command stays readable and diffable
        '/bin/busybox echo "D170_UNAME=$(/bin/busybox uname -r)"',
        '/bin/busybox echo "D170_FILESYSTEMS_BEGIN"',
        "/bin/busybox cat /proc/filesystems",
        '/bin/busybox echo "D170_FILESYSTEMS_END"',
        "/bin/busybox ls -l /lib/modules 2>&1",
        "/bin/busybox cat /proc/modules 2>&1",
    ])
    image = opts.work / "initramfs-info.cpio"
    built = probe.build_image(opts.rootfs_tar, util_main, payload, workload, image)
    sock = opts.work / f"{TAG}-info.sock"
    log = opts.work / f"{TAG}-info.log"
    shared, _known = make_shared_dir(opts.work)
    proc = None
    report: dict = {"image": built}
    try:
        proc = start_virtiofsd(shared, sock, log, rw=True)
        cmd = ch_cmd(opts.kernel, image, opts.memory, sock, quiet=False)
        report["ch_cmd"] = " ".join(cmd)
        wall, code, out, err = probe._run(cmd, timeout=opts.timeout)
        report["boot"] = {"wall_s": round(wall, 4), "exit": code}
        keep = [ln for ln in out.splitlines()
                if ln.startswith("D170_") or "virtio" in ln.lower() or "fuse" in ln.lower()
                or (ln.strip() and not ln.startswith("["))]
        report["guest_lines"] = keep[-120:]
        report["stderr_tail"] = err[-600:]
    except ShareError as exc:
        report["failure"] = str(exc)
    finally:
        report["virtiofsd_stop"] = stop_virtiofsd(proc)
    return report


def probe_single_connection(opts: argparse.Namespace, shared: Path, sock: Path, log: Path,
                            image: Path, shared_mem: str) -> dict:
    """Can ONE virtiofsd serve a SECOND VM after the first powers off? Measured, not assumed.

    This decides whether a per-call VM arm could keep a pool of warm daemons. The first cost
    measurement tried a warm daemon and 11 of 12 calls hung to the timeout, with the daemon's
    log reading "Client disconnected, shutting down" — so the answer looks like no, and this
    boots two VMs against one daemon to say so with its own numbers.
    """
    daemon = start_virtiofsd(shared, sock, log, rw=True)
    cmd = ch_cmd(opts.kernel, image, shared_mem, sock)
    out = {"daemon_pid": daemon.pid}
    try:
        for n in (1, 2):
            started = time.perf_counter()
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
            out[f"vm{n}"] = {"wall_s": round(time.perf_counter() - started, 3),
                             "exit": done.returncode,
                             "mount_rc": parse_serial(done.stdout).get("mount_rc"),
                             "stderr_tail": done.stderr[-200:]}
            out[f"daemon_alive_after_vm{n}"] = daemon.poll() is None
    except subprocess.TimeoutExpired:
        out["vm2"] = {"timeout_s": 30, "verdict": "hung — the daemon serves one VM only"}
    finally:
        out["stop"] = stop_virtiofsd(daemon)
    out["conclusion"] = ("one virtiofsd serves ONE VM lifetime; a per-call path must start its "
                         "own daemon per call" if out.get("vm2", {}).get("mount_rc") != "0"
                         else "the daemon served a second VM")
    return out


def verb_cost(opts: argparse.Namespace) -> dict:
    """What a share adds to one per-call boot. Four arms, identical kernel and image size.

    vm_control        phase 1's VM arm: no share, no shared memory backend
    vm_sharedmem      shared=on only — the price of making guest memory shareable
    vm_share_warm     share attached and mounted, virtiofsd already running (a pool)
    vm_share_percall  virtiofsd started and stopped inside every call (a true per-call path)
    """
    util_main = resolve_util_main(opts.util_main)
    opts.work.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"name": "d170", "k": [1, 2, 3]}).encode() + b"\n"
    shared, _known = make_shared_dir(opts.work)

    control_img = opts.work / "initramfs-cost-control.cpio"
    share_img = opts.work / "initramfs-cost-share.cpio"
    marker = "D170-COST"
    built = {
        "control": probe.build_image(opts.rootfs_tar, util_main, payload,
                                     control_script(payload_path=probe.GUEST_PAYLOAD),
                                     control_img),
        "share": probe.build_image(opts.rootfs_tar, util_main, payload,
                                   guest_script(write_text=marker, with_python=True,
                                                payload_path=probe.GUEST_PAYLOAD), share_img),
    }
    # The modules go into BOTH images, so every arm unpacks an initramfs of the same size and
    # the delta measures the SHARE (insmod, device, mount) rather than a bigger image. The
    # control image carries them without loading them.
    if not opts.no_modules:
        built["control_modules"] = append_modules(control_img, opts.modules)
        built["share_modules"] = append_modules(share_img, opts.modules)
    sock = opts.work / f"{TAG}-cost.sock"
    log = opts.work / f"{TAG}-cost.log"
    shared_mem = f"{opts.memory},shared=on"
    report: dict = {"images": built, "n": opts.n, "memory": opts.memory,
                    "memory_shared": shared_mem, "virtiofsd": resolve_virtiofsd(),
                    "arms": {}}

    def sample(cmd: list[str], n: int, per_call: bool) -> dict:
        samples: list[float] = []
        first = None
        failures = 0
        for _ in range(n):
            daemon = None
            started = time.perf_counter()
            try:
                if per_call:
                    daemon = start_virtiofsd(shared, sock, log, rw=True)
                done = subprocess.run(cmd, capture_output=True, text=True,
                                      timeout=opts.timeout, check=False)
            finally:
                if daemon is not None:
                    stop_virtiofsd(daemon)
            samples.append(time.perf_counter() - started)
            if done.returncode != 0:
                failures += 1
            if first is None:
                first = {"exit": done.returncode, "out_tail": done.stdout[-200:],
                         "err_tail": done.stderr[-200:],
                         "guest": parse_serial(done.stdout)}
        return {**probe.stats(samples), "failed_calls": failures, "first_call": first}

    # The arms are INTERLEAVED, one call each per round, because this host is shared: a first
    # measurement ran the arms in blocks and produced a NEGATIVE delta (the share arm's median
    # below the no-share control's), which is not a physical result — it is load drift between
    # blocks. Interleaving makes drift hit every arm equally.
    arm_cmds = {
        "vm_control": (ch_cmd(opts.kernel, control_img, opts.memory, None), False),
        "vm_sharedmem": (ch_cmd(opts.kernel, control_img, shared_mem, None), False),
        "vm_share_percall": (ch_cmd(opts.kernel, share_img, shared_mem, sock), True),
    }
    try:
        collected: dict[str, list[dict]] = {name: [] for name in arm_cmds}
        for _round in range(opts.n):
            for name, (cmd, per_call) in arm_cmds.items():
                collected[name].append(sample(cmd, 1, per_call))
        for name, runs in collected.items():
            samples = [r["median_ms"] / 1000.0 for r in runs]
            report["arms"][name] = {
                **probe.stats(samples),
                "failed_calls": sum(r["failed_calls"] for r in runs),
                "first_call": runs[0]["first_call"],
            }
        report["pooled_daemon"] = probe_single_connection(opts, shared, sock, log, share_img,
                                                         shared_mem)
    except ShareError as exc:
        report["failure"] = str(exc)
    finally:
        report["virtiofsd_log"] = tail(log, 400)

    arms = report["arms"]
    if "vm_control" in arms and "vm_share_percall" in arms:
        report["delta_ms"] = {
            "sharedmem_only": round(arms["vm_sharedmem"]["median_ms"]
                                    - arms["vm_control"]["median_ms"], 2),
            "share_percall": round(arms["vm_share_percall"]["median_ms"]
                                   - arms["vm_control"]["median_ms"], 2),
            "share_percall_p90": round(arms["vm_share_percall"]["p90_ms"]
                                       - arms["vm_control"]["p90_ms"], 2),
            # The share's OWN cost, isolated: both arms boot with shared=on, so the only
            # difference is virtiofsd + the device + insmod + mount. The comparison against
            # vm_control mixes in the memory backend, which measured REPRODUCIBLY FASTER with
            # shared=on (-124 ms and -219 ms in two runs) and therefore masks the share cost.
            "share_vs_sharedmem": round(arms["vm_share_percall"]["median_ms"]
                                        - arms["vm_sharedmem"]["median_ms"], 2),
            "share_vs_sharedmem_p90": round(arms["vm_share_percall"]["p90_ms"]
                                            - arms["vm_sharedmem"]["p90_ms"], 2),
        }
    (opts.work / "fsshare-results.json").write_text(json.dumps(report, indent=1, default=str))
    return report


def _args(argv: list[str]) -> argparse.Namespace:
    work = Path("/tmp/d170")  # noqa: S108 — the probe's own scratch dir, where phase 1 extracted its assets
    #: The kernel phase 1 measured has no virtiofs; the one extracted from linux-virt
    #: 6.12.120-r0 carries the matching modules, so it is preferred when present.
    matched = work / "assets" / "virt-6.12.120-0-virt"
    default_kernel = (matched / "vmlinuz-virt" if (matched / "vmlinuz-virt").exists()
                      else work / "assets" / "vmlinuz-virt")
    parser = argparse.ArgumentParser(description=__doc__ or "")
    parser.add_argument("verb", choices=("share", "call", "result", "secret", "cost", "info"))
    parser.add_argument("--kernel", type=Path, default=default_kernel)
    parser.add_argument("--modules", type=Path, default=matched,
                        help="directory holding fuse.ko.gz and virtiofs.ko.gz for --kernel")
    parser.add_argument("--no-modules", action="store_true",
                        help="do not append the modules (reproduces the first, failed probe)")
    parser.add_argument("--rootfs-tar", type=Path,
                        default=work / "assets" / "alpine-minirootfs.tar.gz")
    parser.add_argument("--util-main", type=Path, default=None)
    parser.add_argument("--work", type=Path, default=work)
    parser.add_argument("--memory", default="512M")
    parser.add_argument("--readonly", action="store_true",
                        help="serve the share read-only and expect the guest's write to fail")
    parser.add_argument("-n", type=int, default=12)
    #: `result`: how large a stdout to send back THROUGH THE SHARE. The default dwarfs the
    #: serial console's capped tail (4,000 chars), which is the point of the arm; an
    #: observation-sized payload is the ordinary case a per-call path must carry.
    parser.add_argument("--result-bytes", type=int, default=262144)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--quiet-json", action="store_true",
                        help="omit the serial log from the printed report")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    opts = _args(argv)
    try:
        verbs = {"share": verb_share, "call": verb_call, "result": verb_result,
                 "secret": verb_secret,
                 "cost": verb_cost, "info": verb_info}
        report = verbs[opts.verb](opts)
    except ShareError as exc:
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
