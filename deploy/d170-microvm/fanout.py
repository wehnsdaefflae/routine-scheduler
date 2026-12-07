"""D170 caveat PROBE — where does the SHARE COUNT start to hurt? NOT A LIVE PATH.

Nothing in the engine imports this file, and nothing should — the same promise its neighbours
`probe.py`, `fsshare.py` and `rootset.py` make. It answers one caveat `README.md` records
against gap 5, in that file's own words: "Five is not many. Five daemons cost 3.54 s of boot
on an otherwise-busy box; a real routine can hold more roots than that, and nothing here
measures where the device count or the daemon memory starts to hurt."

So this arm boots ONE guest with an increasing number of shares and measures, per boot:

  * wall-clock boot time of the whole call (hypervisor start to exit),
  * every virtiofsd's own RSS, read from `/proc/<pid>/status` WHILE THE GUEST IS UP — the
    daemons are started here, so their pids are known rather than guessed,
  * the hypervisor's peak `VmHWM`, sampled the same way `probe.vm_footprint` samples it,
  * whether every share ACTUALLY MOUNTED inside the guest and round-tripped its own bytes,
  * the hypervisor's exit status and what its stderr said if it refused the configuration.

Why the mount check is not optional. `README.md` records that a guest whose virtiofs mount
FAILED still writes into the tmpfs at the unmounted mountpoint and gets rc 0 back, so a boot
that exits 0 with twenty silently-unmounted shares looks exactly like a boot that worked. A
scale figure taken from the boot's exit code alone would be a measurement of nothing. Every
share is therefore seeded with TAG-SPECIFIC NONCED content the guest must read back, and the
guest's write into each share must be visible to the HOST afterwards.

All shares here are read-write. The rights split is gap 5's claim and is not re-measured; what
this arm adds is the COUNT, and keeping every share the same kind is what makes the per-share
cost a single number rather than a mixture of two.

What this does NOT answer, and must not be read as answering: it boots the shares SEQUENTIALLY,
one guest at a time, so it measures the cost of N shares in ONE call and not of N concurrent
calls each with its own shares (phase 1's `concurrency` arm measured that shape without
shares); the shares are directories this probe made, so there is no engine composition in it
(that is gap 5's `rootset.py`); and it says nothing about throughput through a share.

usage:
  fanout.py sweep  [--counts 1,2,5,10,20] [--repeat 2] [--quiet-json]
                   one boot per count, `--repeat` times each, with the per-share marginal cost
  fanout.py once   [--shares N] [--quiet-json]
                   a single boot at one count, with its full evidence
"""

from __future__ import annotations

import argparse
import itertools
import json
import secrets
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import fsshare  # noqa: E402 — the sibling probe's proven daemon/boot helpers
import probe  # noqa: E402 — phase 1's image builder and command line

GUEST_ROOT = "/shares"
#: One file per share, seeded with the share's own tag, so a mount that landed on the wrong
#: directory cannot pass as the right one.
KNOWN = "fan-known.txt"
GUEST_WROTE = "fan-guest-wrote.txt"
TAG_PREFIX = "d170fan"
#: How often the daemons' and the hypervisor's /proc entries are read while the guest runs.
SAMPLE_S = 0.01


def tag_for(index: int) -> str:
    """The virtio-fs tag of the index'th share — the guest mounts by tag."""
    return f"{TAG_PREFIX}{index}"


def make_shares(work: Path, count: int) -> list[dict]:
    """`count` fresh share directories, each with its own tag, socket and daemon log."""
    base = work / "fanout-shares"
    shares = []
    for index in range(count):
        tag = tag_for(index)
        host_path = base / tag
        host_path.mkdir(parents=True, exist_ok=True)
        shares.append({"index": index, "tag": tag, "host_path": host_path,
                       "sock": work / f"{tag}.sock", "log": work / f"{tag}.log",
                       "guest_path": f"{GUEST_ROOT}/{tag}"})
    return shares


def seed_shares(shares: list[dict]) -> dict:
    """Put one nonced, tag-specific known file in every share and clear any stale write.

    A stale `GUEST_WROTE` from an earlier boot would read as this boot's success, which is the
    exact way a scale measurement turns into a fiction as the counts grow.
    """
    seeded = {}
    for share in shares:
        content = (f"D170-FANOUT tag={share['tag']} of={len(shares)} "
                   f"nonce={secrets.token_hex(8)}")
        (share["host_path"] / KNOWN).write_text(content + "\n", encoding="ascii")
        (share["host_path"] / GUEST_WROTE).unlink(missing_ok=True)
        seeded[share["tag"]] = content
    return seeded


def guest_script(shares: list[dict]) -> str:
    """The guest's init: mount every tag, read its known file back, write into it.

    Every step echoes its own return code keyed BY TAG, so one share's success cannot be
    reported as another's. No braces anywhere: `probe.INIT` is a format string.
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
            f"/bin/busybox echo written-by-guest > {path}/{GUEST_WROTE} 2>/dev/null",
            f'/bin/busybox echo "D170_WRITE_{tag}=$?"',
        ]
    # The PCI census: the ceiling this arm finds is enforced by the PCI bus, and the hypervisor
    # only says so in an error. Counting the devices the guest itself sees turns "30 works, 31
    # is refused" from an inference about slots into a budget read off the bus.
    ls_pci = "/bin/busybox ls /sys/bus/pci/devices 2>/dev/null"
    tr_nl = "/bin/busybox tr '\\n' ' '"
    lines += ["/bin/busybox mount -t sysfs sys /sys 2>/dev/null",
              '/bin/busybox echo "D170_SYSFS_RC=$?"',
              f'/bin/busybox echo "D170_PCI_DEVICES=$({ls_pci} | /bin/busybox wc -l)"',
              f'/bin/busybox echo "D170_PCI_LIST=$({ls_pci} | {tr_nl})"']
    lines += ["/bin/busybox sync",
              '/bin/busybox echo "D170_ALL_DONE=0"',
              "/bin/busybox sync"]
    return "\n".join(lines)


def parse_guest(out: str, shares: list[dict]) -> dict:
    """Pull each tag's four answers (mount, read, bytes, write) out of the serial log."""
    found = {s["tag"]: {"mount_rc": None, "read_rc": None, "write_rc": None, "bytes": None}
             for s in shares}
    prefixes = (("mount_rc", "D170_MOUNT_"), ("read_rc", "D170_READ_"),
                ("write_rc", "D170_WRITE_"), ("bytes", "D170_BYTES_"))
    for raw in out.splitlines():
        line = raw.strip()
        for share in shares:
            tag = share["tag"]
            for key, prefix in prefixes:
                if line.startswith(prefix + tag + "="):
                    found[tag][key] = line.split("=", 1)[1]
    return found


def parse_pci(out: str) -> dict:
    """The PCI device census the guest read out of its own sysfs.

    The ceiling this arm finds is a PCI one and the hypervisor states it only as an error, so
    the slot budget is read from the bus instead of inferred: how many devices the guest sees
    at a count that boots tells you how many slots a share consumes and how many the machine
    model spends before any share is attached.
    """
    found: dict = {"sysfs_rc": None, "devices": None, "list": None}
    for raw in out.splitlines():
        line = raw.strip()
        for key, prefix in (("sysfs_rc", "D170_SYSFS_RC="), ("devices", "D170_PCI_DEVICES="),
                            ("list", "D170_PCI_LIST=")):
            if line.startswith(prefix):
                found[key] = line.split("=", 1)[1].strip()
    return found


def ch_cmd_multi(kernel: Path, image: Path, memory: str, shares: list[dict]) -> list[str]:
    """Phase 1's command line with one `--fs` device per share.

    `shared=on` is added exactly once however many devices there are: cloud-hypervisor
    validates vhost-user configuration before booting anything and refuses it outright
    without shareable guest memory (`VhostUserRequiresSharedMemory`).
    """
    if shares and "shared=on" not in memory:
        memory = f"{memory},shared=on"
    cmd = probe.ch_cmd(kernel, image, memory, quiet=False)
    for share in shares:
        cmd += ["--fs", f"tag={share['tag']},socket={share['sock']}"]
    return cmd


def _vm_kb(pid: int, field: str) -> int | None:
    """One `/proc/<pid>/status` memory field in kB, or None once the process is gone."""
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith(field + ":"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def boot_and_sample(cmd: list[str], pids: list[int], serial: Path,
                    timeout: int) -> tuple[dict, str]:
    """Run the hypervisor, sampling every daemon's RSS and the hypervisor's peak, live.

    The serial console goes to a FILE rather than a pipe: at twenty shares the guest's own
    output is large enough that a pipe nobody is draining while we poll would deadlock the
    boot, and a measurement that hangs at the counts it was built to reach is useless.
    """
    peaks = dict.fromkeys(pids, 0)
    lasts = dict.fromkeys(pids, 0)
    samples = dict.fromkeys(pids, 0)
    hyper_hwm = 0
    hyper_samples = 0
    started = time.perf_counter()
    with serial.open("wb") as out:
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.PIPE)
        status_deadline = started + timeout
        while proc.poll() is None:
            for pid in pids:
                rss = _vm_kb(pid, "VmRSS")
                if rss is not None:
                    peaks[pid] = max(peaks[pid], rss)
                    lasts[pid] = rss
                    samples[pid] += 1
            hwm = _vm_kb(proc.pid, "VmHWM")
            if hwm is not None:
                hyper_hwm = max(hyper_hwm, hwm)
                hyper_samples += 1
            if time.perf_counter() > status_deadline:
                proc.kill()
                break
            time.sleep(SAMPLE_S)
        _, err = proc.communicate(timeout=30)
    wall = time.perf_counter() - started
    total_peak = sum(peaks.values())
    report = {
        "wall_s": round(wall, 4),
        "exit": proc.returncode,
        "devices": len(pids),
        "hypervisor_peak_vmhwm_kb": hyper_hwm,
        "hypervisor_poll_samples": hyper_samples,
        "daemon_rss_peak_kb": {str(p): peaks[p] for p in pids},
        "daemon_rss_last_kb": {str(p): lasts[p] for p in pids},
        "daemon_rss_samples": {str(p): samples[p] for p in pids},
        "daemon_rss_peak_total_kb": total_peak,
        "daemon_rss_peak_mean_kb": round(total_peak / len(pids), 1) if pids else None,
        "stderr_tail": (err.decode(errors="replace") if err else "")[-1200:],
    }
    return report, serial.read_text(errors="replace")


def one_boot(opts: argparse.Namespace, count: int) -> dict:
    """ONE guest with `count` shares, with the whole verdict for that boot.

    The verdict's clauses are built so that no one of them can pass by accident:

      * `every_share_mounted` — one `mount -t virtiofs <tag>` per share exited 0 in the guest.
        Without it the next clause's failure could not be told from a daemon that never bound.
      * `every_share_read_its_own_bytes` — the nonced TAG-SPECIFIC content, so a share that
        mounted a different directory than its tag names cannot pass as that share. This is
        the clause that rules out the silent-tmpfs failure README records.
      * `every_share_took_the_write` — the guest's write exited 0 AND THE HOST reads back what
        it wrote: a write that lived in the guest's page cache, or in its tmpfs at an unmounted
        mountpoint, is not a success.
      * `shares_booted_is_the_count` — as many shares in the verdict as the arm claims to have
        booted, so a boot that quietly attached fewer devices cannot be reported as this count.
      * `every_daemon_was_sampled` — every daemon's `/proc` was read at least once while the
        guest was up. Without it a memory figure of 0 kB would read as a thrifty daemon rather
        than as a measurement that never happened.
      * `hypervisor_exit_zero` — and it is NOT sufficient on its own, which is this arm's
        whole point.
    """
    work: Path = opts.work
    work.mkdir(parents=True, exist_ok=True)
    shares = make_shares(work, count)
    seeded = seed_shares(shares)
    util_main = fsshare.resolve_util_main(opts.util_main)
    image = work / "initramfs-fanout.cpio"
    built = probe.build_image(opts.rootfs_tar, util_main, b"", guest_script(shares), image)
    mods = fsshare.append_modules(image, opts.modules)

    report: dict = {"count": count, "image": built, "modules": mods,
                    "virtiofsd": fsshare.resolve_virtiofsd(),
                    "shares": [s["tag"] for s in shares], "seeded": seeded}
    procs: list[subprocess.Popen] = []
    serial_text = ""
    try:
        daemon_t0 = time.perf_counter()
        for share in shares:
            share["log"].unlink(missing_ok=True)
            procs.append(fsshare.start_virtiofsd(share["host_path"], share["sock"],
                                                 share["log"], rw=True))
        report["daemon_start_s"] = round(time.perf_counter() - daemon_t0, 4)
        report["virtiofsd_pids"] = [p.pid for p in procs]
        cmd = ch_cmd_multi(opts.kernel, image, opts.memory, shares)
        report["ch_cmd"] = " ".join(cmd)
        serial = work / f"fanout-serial-{count}.log"
        boot, serial_text = boot_and_sample(cmd, [p.pid for p in procs], serial, opts.timeout)
        report["boot"] = boot
        report["serial"] = serial_text[-4000:]
        report["guest"] = parse_guest(serial_text, shares)
        report["pci"] = parse_pci(serial_text)
    except fsshare.ShareError as exc:
        report["failure"] = {"stage": "virtiofsd-start", "detail": str(exc),
                             "started_daemons": len(procs)}
    finally:
        report["virtiofsd_stop"] = [fsshare.stop_virtiofsd(p) for p in procs]
        report["virtiofsd_log_tails"] = {s["tag"]: fsshare.tail(s["log"], 400)
                                         for s in shares[:3]}

    guest = report.get("guest", {})
    per_share = {}
    for share in shares:
        tag = share["tag"]
        said = guest.get(tag, {})
        wrote = share["host_path"] / GUEST_WROTE
        on_host = wrote.exists()
        per_share[tag] = {
            "mounted": said.get("mount_rc") == "0",
            "read_its_own_bytes": (said.get("bytes") or "").strip() == seeded.get(tag),
            "write_exit_in_guest": said.get("write_rc"),
            "write_reached_the_host": on_host,
            "write_text_on_host": (wrote.read_text(errors="replace").strip()
                                   if on_host else None),
        }
    report["per_share"] = per_share
    boot = report.get("boot", {})
    daemon_samples = boot.get("daemon_rss_samples", {})
    clauses = {
        "shares_booted_is_the_count": len(per_share) == count,
        "every_share_mounted": bool(per_share) and all(v["mounted"]
                                                       for v in per_share.values()),
        "every_share_read_its_own_bytes": bool(per_share) and all(
            v["read_its_own_bytes"] for v in per_share.values()),
        "every_share_took_the_write": bool(per_share) and all(
            v["write_exit_in_guest"] == "0" and v["write_reached_the_host"]
            for v in per_share.values()),
        "every_daemon_was_sampled": bool(daemon_samples) and all(
            n > 0 for n in daemon_samples.values()),
        "hypervisor_exit_zero": boot.get("exit") == 0,
        "mounted_count": sum(1 for v in per_share.values() if v["mounted"]),
    }
    clauses["passed"] = all(clauses[k] for k in (
        "shares_booted_is_the_count", "every_share_mounted",
        "every_share_read_its_own_bytes", "every_share_took_the_write",
        "every_daemon_was_sampled", "hypervisor_exit_zero"))
    report["verdict"] = clauses
    return report


def marginal(rows: list[dict]) -> dict:
    """The per-share marginal cost between adjacent counts, boot and daemon memory alike.

    A total at one count says nothing about where the count starts to hurt; the difference
    between two adjacent counts divided by the shares between them does. Only boots whose own
    verdict PASSED feed this, because a boot whose shares did not mount is cheap for the wrong
    reason.
    """
    good = [r for r in rows if r.get("verdict", {}).get("passed")]
    by_count: dict[int, list[dict]] = {}
    for row in good:
        by_count.setdefault(row["count"], []).append(row)
    table = []
    for count in sorted(by_count):
        walls = [r["boot"]["wall_s"] for r in by_count[count]]
        totals = [r["boot"]["daemon_rss_peak_total_kb"] for r in by_count[count]]
        hypers = [r["boot"]["hypervisor_peak_vmhwm_kb"] for r in by_count[count]]
        starts = [r.get("daemon_start_s", 0) for r in by_count[count]]
        table.append({
            "count": count, "boots": len(walls),
            "boot_wall_s_median": round(statistics.median(walls), 4),
            "boot_wall_s_min": round(min(walls), 4),
            "boot_wall_s_max": round(max(walls), 4),
            "daemon_start_s_median": round(statistics.median(starts), 4),
            "daemon_rss_total_kb_median": round(statistics.median(totals), 1),
            "daemon_rss_per_share_kb": round(statistics.median(totals) / count, 1),
            "hypervisor_peak_vmhwm_kb_median": round(statistics.median(hypers), 1),
        })
    steps = []
    for prev, cur in itertools.pairwise(table):
        span = cur["count"] - prev["count"]
        steps.append({
            "from": prev["count"], "to": cur["count"],
            "boot_ms_per_extra_share": round(
                1000 * (cur["boot_wall_s_median"] - prev["boot_wall_s_median"]) / span, 2),
            "daemon_kb_per_extra_share": round(
                (cur["daemon_rss_total_kb_median"] - prev["daemon_rss_total_kb_median"])
                / span, 1),
            "hypervisor_kb_per_extra_share": round(
                (cur["hypervisor_peak_vmhwm_kb_median"]
                 - prev["hypervisor_peak_vmhwm_kb_median"]) / span, 1),
        })
    return {"per_count": table, "marginal": steps,
            "counts_that_failed": sorted({r["count"] for r in rows
                                          if not r.get("verdict", {}).get("passed")})}


def verb_once(opts: argparse.Namespace) -> dict:
    """One boot at one count, with its full evidence."""
    row = one_boot(opts, opts.shares)
    return {"mode": "fanout-once", "row": row, "verdict": row["verdict"]}


def verb_sweep(opts: argparse.Namespace) -> dict:
    """One boot per count, `--repeat` times each — a single boot is an anecdote.

    The counts are swept in order and each repeat is a fresh image, fresh daemons and freshly
    seeded shares, so one boot's leftovers cannot flatter the next. A count that FAILS does not
    stop the sweep: where and how it fails is the answer this arm owes.
    """
    counts = [int(c) for c in opts.counts.split(",") if c.strip()]
    rows = []
    for repeat in range(opts.repeat):
        for count in counts:
            row = one_boot(opts, count)
            row["repeat"] = repeat
            rows.append(row)
    summary = marginal(rows)
    thin = [{"count": r["count"], "repeat": r["repeat"],
             "wall_s": r.get("boot", {}).get("wall_s"),
             "exit": r.get("boot", {}).get("exit"),
             "daemon_rss_total_kb": r.get("boot", {}).get("daemon_rss_peak_total_kb"),
             "daemon_rss_mean_kb": r.get("boot", {}).get("daemon_rss_peak_mean_kb"),
             "hypervisor_peak_kb": r.get("boot", {}).get("hypervisor_peak_vmhwm_kb"),
             "guest_pci_devices": r.get("pci", {}).get("devices"),
             "mounted": r["verdict"]["mounted_count"],
             "passed": r["verdict"]["passed"],
             "failure": r.get("failure", {}).get("detail"),
             "stderr_tail": r.get("boot", {}).get("stderr_tail", "")[-300:]}
            for r in rows]
    out = {"mode": "fanout-sweep", "counts": counts, "repeat": opts.repeat,
           "rows": thin, "summary": summary,
           "verdict": {"passed": all(r["passed"] for r in thin),
                       "counts_passed": sorted({r["count"] for r in thin if r["passed"]}),
                       "counts_failed": summary["counts_that_failed"]}}
    (opts.work / "fanout-results.json").write_text(
        json.dumps({"summary": out, "rows": rows}, indent=1, default=str))
    return out


def _args(argv: list[str]) -> argparse.Namespace:
    work = Path("/tmp/d170")  # noqa: S108 — the probe's own scratch dir, as its siblings use
    matched = work / "assets" / "virt-6.12.120-0-virt"
    default_kernel = (matched / "vmlinuz-virt" if (matched / "vmlinuz-virt").exists()
                      else work / "assets" / "vmlinuz-virt")
    parser = argparse.ArgumentParser(description=__doc__ or "")
    parser.add_argument("verb", choices=("sweep", "once"))
    parser.add_argument("--counts", default="1,2,5,10,20",
                        help="share counts to boot, in order")
    parser.add_argument("--repeat", type=int, default=2,
                        help="boots per count — one boot is an anecdote")
    parser.add_argument("--shares", type=int, default=5, help="the count for `once`")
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
    try:
        report = {"sweep": verb_sweep, "once": verb_once}[opts.verb](opts)
    except fsshare.ShareError as exc:
        print(json.dumps({"failure": str(exc)}, indent=1))
        return 2
    if opts.quiet_json:
        report.pop("serial", None)
        if isinstance(report.get("row"), dict):
            report["row"].pop("serial", None)
    print(json.dumps(report, indent=1, default=str))
    verdict = report.get("verdict")
    if verdict is not None and not verdict.get("passed"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
