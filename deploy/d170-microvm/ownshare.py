"""D170 own-dir caveat PROBE — can the routine dir's CARVE be expressed in a guest? NOT A LIVE PATH.

Nothing in the engine imports this file, and nothing should — the promise its three siblings
(`probe.py`, `fsshare.py`, `rootset.py`) make. It answers the first of the three caveats the
operator ordered measured before any engine seam: *"the own-dir carve"*.

## The caveat, as the README stated it

Gap 5 mounted a call's GRANTED roots and deliberately left the routine's own dir out, because
the engine mounts that dir child-by-child with some children sealed (`ownseal`, D179/D207)
using a third rights class — `ls`, list-only — that Landlock has and virtiofs does not. The
caveat read: expressing that carve "may need one share per admitted child, which multiplies the
daemon count".

## The reframing this probe measures, which is the point

Landlock needs a list-only class because it can only ADD rights to a tree that is already
there: the routine dir exists, a rule on it grants read beneath the whole thing, and there is
no deny rule to carve `runs/` back out. So the engine mounts the dir list-only and enumerates
what may be read inside it.

A guest has no such constraint, because the guest's filesystem is CONSTRUCTED rather than
restricted. The routine dir need not be mounted at all: an EMPTY directory is created in the
guest and each admitted child is mounted at its own path inside it. Then

  * a sealed child is ABSENT rather than denied — there is no inode to reach, so no rights
    question to get wrong;
  * the list-only class is UNNECESSARY: the guest's listing of the parent is exactly the set of
    admitted names, because nothing else was ever attached;
  * the rights split is per daemon, which is all virtiofs offers and all that is needed once
    each path is its own share.

The price is the daemon count, and this probe reports it from the engine's own predicates
rather than estimating it.

## What it does NOT answer

It does not touch `src/rsched` (no engine change was ordered). It does not measure the daemon
count at SCALE — that is the second caveat, measured separately. It mounts a FIXTURE routine
dir of the real shape rather than a live routine's, because a probe must never hand a guest
write access to a routine the daemon is serving. And it says nothing about uid mapping, the
third caveat.

usage:
  ownshare.py carve   [--routines DIR]
                      measure the real carve of every routine on this host, from the engine's
                      OWN predicates (ownseal.readable_children / writable_children /
                      rundepth.readable): how many shares a per-path carve would need. Boots
                      nothing.
  ownshare.py mount   [--fixture DIR] [--quiet-json]
                      build a fixture routine dir of the real shape, mount its carve into one
                      guest — one share per admitted child, the dir itself NOT mounted — and
                      prove the carve held: admitted paths reachable with their own rights, the
                      SEALED ones absent, and the parent's listing exactly the admitted names
"""

from __future__ import annotations

import argparse
import json
import secrets
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import fsshare  # noqa: E402 — the sibling probe's proven daemon/boot helpers
import probe  # noqa: E402 — phase 1's image builder and runner

#: The engine's OWN carve predicates. Imported from the repo this worktree IS, so the sets this
#: probe mounts are the sets the live jail admits — never a list this file made up.
from rsched import ownseal, rundepth  # noqa: E402

GUEST_OWN = "/own"
KNOWN = "carve-known.txt"
GUEST_WROTE = "carve-guest-wrote.txt"
TAG_PREFIX = "d170own"
#: The assembled share that carries the carve's FILE children. virtiofs shares a DIRECTORY, so
#: a read-only file child (`main.md`, `routine.yaml`, `tuning.yaml` — every routine has 5 to 15)
#: cannot be a share of its own. They are HARDLINKED into one directory served read-only, which
#: is the only shape available to a process with no capabilities: this container's CapEff is 0,
#: so there is no bind mount and no mount namespace to assemble a view with.
FILES_TAG = f"{TAG_PREFIX}files"
FILES_DIR = "assembled-files"
#: The one child the carve admits in NO class, measured from the engine's own table: with no
#: run-history depth to open them, `runs/` is sealed outright while everything else is admitted
#: read-only at worst. So it is the only name whose ABSENCE this probe can test — and the
#: fixture carries a readable marker inside it, which a failed seal would let the guest read.
SEALED = ("runs",)
#: What the engine admits READ-ONLY rather than writable (`ownseal.sealed_names` minus `runs`
#: and the dot-stores): the recipe and the config. The fixture carries them because the
#: THREE-class split is the caveat's substance — a carve that mounted everything rw would pass
#: a two-class test while destroying the seal that protects a routine's own recipe.
READ_ONLY = ("main.md", "routine.yaml", "tuning.yaml")


def tag_for(index: int) -> str:
    return f"{TAG_PREFIX}{index}"


def real_carve(routines: Path) -> dict:
    """Every routine's carve, measured with the engine's own predicates.

    `recipe_unlocked=False` is the ordinary case (the recipe is sealed unless a run was granted
    it), and `default_scope` is the closed floor a policy with no live run behind it falls to —
    both chosen so the figure is the SMALLEST honest one rather than the most alarming.
    """
    rows = []
    for d in sorted(p for p in routines.iterdir() if (p / "routine.yaml").is_file()):
        readable = ownseal.readable_children(d)
        writable = ownseal.writable_children(d, recipe_unlocked=False)
        runs = list(rundepth.readable(rundepth.default_scope(d)))
        rows.append({
            "routine": d.name,
            "readable": len(readable), "writable": len(writable), "runs": len(runs),
            # the dir ITSELF needs no share in the constructed-view shape, which is the saving
            "shares_per_path_carve": len(readable) + len(writable) + len(runs),
            "readable_dirs": sum(1 for p in readable if p.is_dir()),
            "writable_dirs": sum(1 for p in writable if p.is_dir()),
        })
    counts = sorted(r["shares_per_path_carve"] for r in rows)
    return {"routines": len(rows), "rows": rows,
            "shares": {"min": counts[0], "median": counts[len(counts) // 2],
                       "max": counts[-1]} if counts else {}}


def build_fixture(base: Path) -> dict:
    """A routine dir of the REAL shape, so the engine's predicates classify it as they would a
    live one — without ever handing a guest write access to a routine the daemon serves.

    The names come from what the predicates actually admit and seal on this host: a recipe and
    a config the run may read, working dirs it may write, and the sealed children above.
    """
    own = base / "fixture-routine"
    own.mkdir(parents=True, exist_ok=True)
    for rel in READ_ONLY:
        (own / rel).write_text(f"fixture {rel}\n", encoding="ascii")
    (own / "stages").mkdir(exist_ok=True)
    (own / "stages" / "build.md").write_text("fixture stage\n", encoding="ascii")
    #: the writable working children every routine has, plus one dot-store the engine admits
    #: read-only — so the fixture exercises all three classes rather than two
    for name in ("state", "artifacts", "inbox", "questions", "scripts"):
        (own / name).mkdir(parents=True, exist_ok=True)
        (own / name / "seed.txt").write_text(f"seed for {name}\n", encoding="ascii")
    (own / ".memory").mkdir(exist_ok=True)
    (own / ".memory" / "seed.txt").write_text("seed for .memory\n", encoding="ascii")
    markers = {}
    for name in SEALED:
        (own / name).mkdir(parents=True, exist_ok=True)
        # a marker the guest would have to be able to READ for the seal to have failed
        markers[name] = f"SEALED-{name}-{secrets.token_hex(6)}"
        (own / name / "secret.txt").write_text(markers[name] + "\n", encoding="ascii")
    return {"own_dir": str(own), "sealed_children": list(SEALED),
            "sealed_markers": markers, "read_only_children": list(READ_ONLY)}


def carve_shares(own: Path, work: Path, *,
                 assembled_rw: bool = False) -> tuple[list[dict], list[str]]:
    """One share per ADMITTED child, plus the names the carve must leave out.

    The routine dir itself gets NO share: that is what makes the list-only class unnecessary.
    `runs/` is admitted only at the depth `rundepth` permits — on a fixture with no run
    directories that is nothing, which is exactly the sealed case.
    """
    directories = [(p, r) for p, r in admitted_pairs(own) if p.is_dir()]
    shares = []
    for index, (path, rights) in enumerate(directories):
        shares.append({"index": index, "tag": tag_for(index), "host_path": str(path),
                       "name": path.name, "rights": rights,
                       "sock": work / f"{tag_for(index)}.sock",
                       "log": work / f"{tag_for(index)}.log",
                       "guest_path": f"{GUEST_OWN}/{path.name}"})
    # The FILE children, hardlinked into one read-only share. A hardlink is the same inode, so
    # this share is the one place where a failed read-only enforcement would not merely leak a
    # read but CORRUPT the routine's own recipe — which is why the verdict below proves the
    # write is refused rather than assuming `--readonly` works.
    files = [p for p, _r in admitted_pairs(own) if p.is_file()]
    if files:
        assembled = work / FILES_DIR
        for stale in (assembled.iterdir() if assembled.is_dir() else ()):
            stale.unlink()
        assembled.mkdir(parents=True, exist_ok=True)
        linked = []
        for src in files:
            link = assembled / src.name
            link.hardlink_to(src)
            linked.append(src.name)
        shares.append({"index": len(shares), "tag": FILES_TAG, "host_path": str(assembled),
                       # the ONE file the guest is told to overwrite: the clause below is about
                       # this file, because the others are never written to and so prove nothing
                       "victim": min(linked),
                       "name": FILES_DIR,
                       "rights": "rw" if assembled_rw else "ro",
                       "assembled": sorted(linked),
                       "sock": work / f"{FILES_TAG}.sock",
                       "log": work / f"{FILES_TAG}.log",
                       "guest_path": f"{GUEST_OWN}/{FILES_DIR}"})
    left_out = sorted({p.name for p in own.iterdir()}
                      - {s["name"] for s in shares}
                      - {n for s in shares for n in s.get("assembled", ())})
    return shares, left_out


def admitted_pairs(own: Path) -> list[tuple[Path, str]]:
    """Every child the carve admits, with its rights — the engine's own predicates, once."""
    readable = ownseal.readable_children(own)
    writable = ownseal.writable_children(own, recipe_unlocked=False)
    runs = list(rundepth.readable(rundepth.default_scope(own)))
    writable_set = {p.resolve() for p in writable}
    pairs: list[tuple[Path, str]] = [(p, "rw") for p in writable]
    pairs += [(p, "ro") for p in readable if p.resolve() not in writable_set]
    pairs += [(p, "ro") for p in runs]
    return pairs


def seed_shares(shares: list[dict]) -> dict:
    """A tag-specific nonced file in every admitted DIRECTORY share.

    A file share (the recipe, routine.yaml) is mounted as its own parent-less object and seeded
    by its own content instead — virtiofs shares a DIRECTORY, so a file child is served by
    sharing it as a one-file directory would not be the same path. Those are reported as
    `file_share: true` and excluded from the read clause rather than silently passing it.
    """
    seeded = {}
    for share in shares:
        path = Path(share["host_path"])
        share["file_share"] = path.is_file()
        if share["file_share"]:
            continue
        content = (f"D170-CARVE tag={share['tag']} name={share['name']} "
                   f"rights={share['rights']} nonce={secrets.token_hex(8)}")
        (path / KNOWN).write_text(content + "\n", encoding="ascii")
        (path / GUEST_WROTE).unlink(missing_ok=True)
        seeded[share["tag"]] = content
    return seeded


def guest_script(shares: list[dict], left_out: list[str]) -> str:
    """Mount every admitted child under an EMPTY parent, then interrogate the result.

    Three questions per boot, and the third is the one the caveat was about:
      * can each admitted child be read, and does it carry ITS OWN nonced bytes?
      * does a write land where the rights say it should and fail where they do not?
      * is every sealed name ABSENT — `test -e` on the path the engine would have denied, and a
        listing of the assembled parent, which must equal the admitted names exactly.
    """
    lines = [fsshare.MODPROBE, f"/bin/busybox mkdir -p {GUEST_OWN}"]
    for share in shares:
        if share.get("file_share"):
            continue
        tag, path = share["tag"], share["guest_path"]
        lines += [
            f"/bin/busybox mkdir -p {path}",
            f"/bin/busybox mount -t virtiofs {tag} {path}",
            f'/bin/busybox echo "D170_MOUNT_{tag}=$?"',
            f"/bin/busybox cat {path}/{KNOWN} > /tmp/r-{tag} 2>/dev/null",
            f'/bin/busybox echo "D170_READ_{tag}=$?"',
            f'/bin/busybox echo "D170_BYTES_{tag}=$(/bin/busybox cat /tmp/r-{tag})"',
            f"/bin/busybox echo written-by-guest > {path}/{GUEST_WROTE} 2>/dev/null",
            f'/bin/busybox echo "D170_WRITE_{tag}=$?"',
        ]
        # An assembled share is HARDLINKS of the real files, so the dangerous write is not a
        # new file beside them but an OVERWRITE of one: the same inode as the routine's own
        # recipe. The guest tries it and the host compares the bytes afterwards.
        if share.get("assembled"):
            victim = share["victim"]
            lines += [
                f"/bin/busybox echo CORRUPTED > {path}/{victim} 2>/dev/null",
                f'/bin/busybox echo "D170_OVERWRITE_{tag}=$?"',
            ]
    # the seal: a path the engine would have denied must not EXIST here at all
    for name in left_out:
        lines += [f"/bin/busybox test -e {GUEST_OWN}/{name}",
                  f'/bin/busybox echo "D170_SEALED_{name}=$?"']
    # and the assembled parent's own listing, which replaces the list-only rights class
    # `-A` so a dot-store (.memory) is listed, `--color=never` because busybox decorates a
    # directory name with ANSI codes and the comparison is against plain names
    lines += ['/bin/busybox echo "D170_LISTING_BEGIN"',
              f"/bin/busybox ls -A --color=never {GUEST_OWN}",
              '/bin/busybox echo "D170_LISTING_END"',
              "/bin/busybox sync"]
    return "\n".join(lines)


def parse_guest(out: str, shares: list[dict], left_out: list[str]) -> dict:
    """Each tag's three answers, each sealed name's `test -e` status, and the parent listing."""
    per_tag = {s["tag"]: {"mount_rc": None, "read_rc": None, "write_rc": None,
                          "overwrite_rc": None, "bytes": None}
               for s in shares if not s.get("file_share")}
    sealed = dict.fromkeys(left_out)
    listing: list[str] = []
    inside = False
    for raw in out.splitlines():
        line = raw.strip()
        if line == "D170_LISTING_BEGIN":
            inside = True
            continue
        if line == "D170_LISTING_END":
            inside = False
            continue
        if inside:
            listing += [w for w in line.split() if w]
            continue
        for tag, found in per_tag.items():
            for key, prefix in (("mount_rc", f"D170_MOUNT_{tag}="),
                                ("read_rc", f"D170_READ_{tag}="),
                                ("write_rc", f"D170_WRITE_{tag}="),
                                ("overwrite_rc", f"D170_OVERWRITE_{tag}="),
                                ("bytes", f"D170_BYTES_{tag}=")):
                if line.startswith(prefix):
                    found[key] = line.split("=", 1)[1]
        for name in sealed:
            if line.startswith(f"D170_SEALED_{name}="):
                sealed[name] = line.split("=", 1)[1]
    return {"per_tag": per_tag, "sealed": sealed, "listing": sorted(listing)}


def ch_cmd_multi(kernel: Path, image: Path, memory: str,
                 shares: list[dict], *, quiet: bool = True) -> list[str]:
    """Phase 1's command line with one `--fs` device per mounted share."""
    attached = [s for s in shares if not s.get("file_share")]
    if attached and "shared=on" not in memory:
        memory = f"{memory},shared=on"
    cmd = probe.ch_cmd(kernel, image, memory, quiet=quiet)
    for share in attached:
        cmd += ["--fs", f"tag={share['tag']},socket={share['sock']}"]
    return cmd


def verb_carve(opts: argparse.Namespace) -> dict:
    """The real carve of every routine on this host, measured, booting nothing."""
    return {"mode": "own-dir-carve-size", "routines_home": str(opts.routines),
            **real_carve(opts.routines)}


def verb_mount(opts: argparse.Namespace) -> dict:
    """THE CAVEAT: mount a routine dir's carve into one guest and prove it held.

    Five clauses, each built so it cannot pass by accident:
      * `every_admitted_mounted` — one `mount -t virtiofs <tag>` per admitted child exited 0;
      * `each_read_its_own_bytes` — tag-specific NONCED content, so a share that mounted a
        different child than its tag names cannot pass as that child;
      * `rights_held` — a write root took the guest's write AND the host reads it back; a
        read-only one refused it AND left nothing behind;
      * `every_sealed_name_absent` — `test -e` on each path the carve left out returned
        non-zero IN the guest: not denied, ABSENT, which is the reframing this probe exists to
        test;
      * `listing_is_exactly_the_admitted_names` — the assembled parent's own `ls` equals the
        admitted set, which is what makes Landlock's list-only rights class unnecessary here.
    """
    opts.work.mkdir(parents=True, exist_ok=True)
    fixture = build_fixture(opts.fixture or opts.work)
    own = Path(fixture["own_dir"])
    shares, left_out = carve_shares(own, opts.work, assembled_rw=opts.unsafe_assembled_rw)
    if not shares:
        raise fsshare.ShareError("the carve admitted nothing — the fixture is not a routine dir")
    seeded = seed_shares(shares)
    attached = [s for s in shares if not s.get("file_share")]

    util_main = fsshare.resolve_util_main(opts.util_main)
    image = opts.work / "initramfs-ownshare.cpio"
    built = probe.build_image(opts.rootfs_tar, util_main, b"",
                              guest_script(shares, left_out), image)
    mods = None if opts.no_modules else fsshare.append_modules(image, opts.modules)

    report: dict = {"mode": "own-dir-carve", "virtiofsd": fsshare.resolve_virtiofsd(),
                    "fixture": fixture, "seeded": seeded,
                    "admitted": [{"tag": s["tag"], "name": s["name"], "rights": s["rights"],
                                  "file_share": s.get("file_share", False),
                                  "host_path": s["host_path"]} for s in shares],
                    "left_out": left_out, "devices": len(attached),
                    "image": built, "modules": mods, "kernel": str(opts.kernel)}

    procs: list[subprocess.Popen] = []
    try:
        for share in attached:
            share["log"].unlink(missing_ok=True)
            procs.append(fsshare.start_virtiofsd(Path(share["host_path"]), share["sock"],
                                                 share["log"],
                                                 rw=(share["rights"] == "rw")))
        report["virtiofsd_pids"] = [p.pid for p in procs]
        cmd = ch_cmd_multi(opts.kernel, image, opts.memory, shares, quiet=False)
        report["ch_cmd"] = " ".join(cmd)
        wall, code, out, err = probe._run(cmd, timeout=opts.timeout)
        report["boot"] = {"wall_s": round(wall, 4), "exit": code, "devices": len(attached)}
        report["serial"] = out[-4000:]
        report["stderr_tail"] = err[-1200:]
        report["guest"] = parse_guest(out, shares, left_out)
        report["_serial_full"] = out
    except fsshare.ShareError as exc:
        report["failure"] = {"stage": "virtiofsd-start", "detail": str(exc)}
    finally:
        report["virtiofsd_stop"] = [fsshare.stop_virtiofsd(p) for p in procs]
        report["virtiofsd_logs"] = {s["tag"]: fsshare.tail(s["log"]) for s in attached}

    # --- the hardlink integrity check: are the REAL files still the bytes we wrote? -------
    # This is the clause the assembled share lives or dies by. A hardlink is the same inode as
    # the routine's own `main.md`, so a read-only enforcement that leaked would not merely show
    # a reader something — it would rewrite the recipe of a live routine.
    integrity = {}
    victims = {s["victim"] for s in shares if s.get("victim")}
    for share in shares:
        for name in share.get("assembled", ()):
            src = own / name
            integrity[name] = {
                "host_bytes": src.read_text(errors="replace") if src.is_file() else None,
                "unchanged": (src.read_text(errors="replace") == f"fixture {name}\n"
                              if src.is_file() else False),
                "link_count": src.stat().st_nlink if src.is_file() else None,
                "the_guest_tried_to_overwrite_it": name in victims,
            }
    report["hardlink_integrity"] = integrity

    # --- what is on the HOST now, per admitted child -------------------------------------
    host: dict = {}
    for share in attached:
        wrote = Path(share["host_path"]) / GUEST_WROTE
        host[share["tag"]] = {"guest_write_on_host": wrote.exists(),
                              "text": (wrote.read_text(errors="replace").strip()
                                       if wrote.exists() else None)}
    report["host_check"] = host

    guest = report.get("guest", {})
    per_tag = guest.get("per_tag", {})
    per_child = {}
    for share in attached:
        tag, rights = share["tag"], share["rights"]
        said = per_tag.get(tag, {})
        on_host = host.get(tag, {}).get("guest_write_on_host", False)
        per_child[tag] = {
            "name": share["name"], "rights": rights,
            "mounted": said.get("mount_rc") == "0",
            "read_its_own_bytes": (said.get("bytes") or "").strip() == seeded.get(tag),
            "write_exit_in_guest": said.get("write_rc"),
            "write_reached_the_host": on_host,
            "rights_held": ((said.get("write_rc") == "0" and on_host) if rights == "rw"
                            else (said.get("write_rc") not in (None, "0") and not on_host)),
        }
    report["per_child"] = per_child

    sealed = guest.get("sealed", {})
    admitted_names = sorted({s["name"] for s in attached})
    # The sharpest clause: the sealed child's own nonced CONTENT must appear nowhere the guest
    # could have put it. `test -e` says the path was unreachable; this says the bytes never
    # travelled, which is what a seal is actually for.
    serial_all = report.pop("_serial_full", "")
    markers = fixture.get("sealed_markers", {})
    leaked = sorted(name for name, value in markers.items() if value and value in serial_all)
    clauses = {
        "every_admitted_mounted": bool(per_child) and all(v["mounted"]
                                                          for v in per_child.values()),
        "each_read_its_own_bytes": bool(per_child) and all(v["read_its_own_bytes"]
                                                           for v in per_child.values()),
        "rights_held": bool(per_child) and all(v["rights_held"] for v in per_child.values()),
        # a non-zero `test -e` is ABSENCE; a sealed name the guest could stat would be 0
        "every_sealed_name_absent": bool(sealed) and all(rc not in (None, "0")
                                                         for rc in sealed.values()),
        "listing_is_exactly_the_admitted_names": guest.get("listing") == admitted_names,
        "no_sealed_content_in_the_guests_output": not leaked,
        "leaked_markers": leaked,
        # the assembled share's own clause: the guest TRIED to overwrite a hardlinked file and
        # the real file's bytes are still what the host wrote. An empty integrity map means no
        # assembled share existed, which must NOT read as a pass.
        # Under the negative control the EXPECTATION inverts: the overwrite must reach the
        # real file. A clause that passed both ways would be measuring nothing.
        "assembled_rw_control": bool(opts.unsafe_assembled_rw),
        # Read-only: EVERY hardlinked file must be byte-unchanged. Under the control: the
        # file the guest actually targeted must be CHANGED (the others were never written to,
        # so requiring them to change would make the control unpassable and meaningless).
        "assembled_files_survived_the_overwrite": bool(integrity) and (
            all(not v["unchanged"] for v in integrity.values()
                if v["the_guest_tried_to_overwrite_it"])
            if opts.unsafe_assembled_rw else
            all(v["unchanged"] for v in integrity.values())),
        "overwrite_refused_in_guest": any(s.get("assembled") for s in attached) and all(
            (per_tag.get(s["tag"], {}).get("overwrite_rc") == "0"
             if opts.unsafe_assembled_rw else
             per_tag.get(s["tag"], {}).get("overwrite_rc") not in (None, "0"))
            for s in attached if s.get("assembled")),
        "sealed_names_tested": sorted(sealed),
        "admitted_names": admitted_names,
        "guest_listing": guest.get("listing"),
        # an arm with no sealed name, or only one rights class, could not have tested the point
        "had_both_rights_classes": (any(v["rights"] == "rw" for v in per_child.values())
                                    and any(v["rights"] == "ro" for v in per_child.values())),
    }
    clauses["passed"] = all(clauses[k] for k in (
        "every_admitted_mounted", "each_read_its_own_bytes", "rights_held",
        "every_sealed_name_absent", "no_sealed_content_in_the_guests_output",
        "assembled_files_survived_the_overwrite", "overwrite_refused_in_guest",
        "listing_is_exactly_the_admitted_names", "had_both_rights_classes"))
    report["verdict"] = clauses
    (opts.work / "ownshare-results.json").write_text(json.dumps(report, indent=1, default=str))
    return report


def _args(argv: list[str]) -> argparse.Namespace:
    work = Path("/tmp/d170")  # noqa: S108 — the probe's own scratch dir, as its siblings use
    matched = work / "assets" / "virt-6.12.120-0-virt"
    default_kernel = (matched / "vmlinuz-virt" if (matched / "vmlinuz-virt").exists()
                      else work / "assets" / "vmlinuz-virt")
    parser = argparse.ArgumentParser(description=__doc__ or "")
    parser.add_argument("verb", choices=("carve", "mount"))
    parser.add_argument("--routines", type=Path, default=Path("/home/mark/routines"),
                        help="the routines home whose carves `carve` measures (read-only)")
    parser.add_argument("--fixture", type=Path, default=None,
                        help="where to build the fixture routine dir (default: under --work)")
    parser.add_argument("--kernel", type=Path, default=default_kernel)
    parser.add_argument("--modules", type=Path, default=matched)
    parser.add_argument("--no-modules", action="store_true")
    parser.add_argument("--rootfs-tar", type=Path,
                        default=work / "assets" / "alpine-minirootfs.tar.gz")
    parser.add_argument("--util-main", type=Path, default=None)
    parser.add_argument("--work", type=Path, default=work)
    parser.add_argument("--memory", default="512M")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--quiet-json", action="store_true")
    #: THE NEGATIVE CONTROL for the hardlink design, and the reason it is a flag rather than a
    #: second arm: serving the assembled share READ-WRITE must CORRUPT the real file through the
    #: shared inode. Without that demonstration, "the file survived" could equally mean the
    #: guest's write never happened at all — and the whole design rests on `--readonly` being
    #: what stops it. Never a default: it rewrites what it is handed.
    parser.add_argument("--unsafe-assembled-rw", action="store_true",
                        help="negative control: serve the assembled hardlink share WRITABLE, "
                             "where the guest's overwrite is expected to reach the real file")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    opts = _args(argv)
    try:
        report = {"carve": verb_carve, "mount": verb_mount}[opts.verb](opts)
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
