# D170 phase 1 — per-call micro-VM boot cost, measured

**This directory is a probe, not a code path.** Nothing in `src/rsched` imports it, and the
Landlock sandbox (`src/rsched/sandbox.py`, `src/rsched/landlock.py`,
`src/rsched/utils_run.py`) is untouched. It exists to answer one question with numbers:
what would it cost to boot one cloud-hypervisor micro-VM per util call instead of entering
a Landlock jail?

The written-up result for the operator lives in the routine's artifact
`d170-phase1.md`; what follows is the reproduction record.

## The answer in one line

A per-call micro-VM costs **+392 ms median** over today's jail (61.8 ms → 453.9 ms,
**7.3×**) and **~179 MB** of host RSS per concurrent call. A median run makes 31 jailed
calls, so it would pay about **+12 s**; the busiest run observed makes 369, which is
**+2.4 min**. Across batches the delta ranges +392 to +557 ms (see the spread note below),
so those totals are the low end.

## What was measured

Both arms execute the *same* command — the host interpreter against one real util's
`main.py` (`gu json get <payload> name`, chosen because it declares no dependencies, needs
no network and no secret, and its output is deterministic). Four arms, N = 25 each,
one boot CPU, 512 MiB configured guest memory:

| arm | what it is | median | p90 |
|---|---|---|---|
| `bare` | the command, no isolation | 35.7 ms | 36.9 ms |
| `jail` | wrapped as `sandbox.wrap` wraps it today | **61.8 ms** | 68.3 ms |
| `vm` | boot → run the util → power off | **453.9 ms** | 518.8 ms |
| `vm_floor` | the same boot running `busybox true` | 294.1 ms | 327.2 ms |

**Across-batch spread, stated so the headline is not the flattering pick.** Three
independent N ≥ 20 batches on the same host put the jail median at 61.8–86.7 ms and the VM
median at 453.9–643.8 ms, i.e. a delta of **+392 to +557 ms** and a multiple of
**7.3× to 8.7×**. The table shows the last and tightest batch (its VM p90 is 518.8 ms
against a max of 536.5 ms); an earlier batch, taken while this measurement's own image
builds were competing for the box, ran slower in every arm. The conclusion does not turn on
which batch is used — the cost is hundreds of milliseconds per call either way.

Reading the arms against each other decomposes the per-call VM cost:

- **294 ms** hypervisor start + kernel boot + unpacking a 37 MB initramfs,
- **~160 ms** cold interpreter start inside the guest — the host pays ~36 ms for the same
  work, because the guest's page cache is empty at every boot by construction. (The earlier,
  slower batches put this component at ~240 ms; it is the part that varies most.)

How much of the floor is the image size is the one figure here that is NOT settled. A
back-to-back batch (N = 20 per image) measured a 1.5 MB busybox-only initramfs at 312 ms
against 425 ms for the 37 MB one, i.e. ~113 ms; but the 37 MB floor measured 325 ms in the
headline table above, so 312 and 325 are within each other's spread and the attribution is
somewhere between ~15 ms and ~110 ms. Either way it is a minority of the floor, and
shrinking the image cannot take the per-call cost below the ~310 ms a busybox-only guest
already costs.

Footprint and concurrency, same image:

- **179 MB** peak hypervisor RSS for one call (`VmHWM` polled on the hypervisor's own pid,
  97 samples); the guest boots the same at a 256 MiB configuration, so the figure is
  dominated by the initramfs being unpacked into guest RAM, not by the memory size.
- 12-core host: 1 → 0.66 s, 4 → 0.82 s, 8 → 1.30 s, 12 → 2.08 s, 24 → 4.76 s for the batch.
  Every VM in every batch produced correct output. Throughput saturates near **6 calls/s**,
  and per-call latency degrades 7× by 24-way, while 24 concurrent calls would hold ~4.3 GB.

## Guest assets — provenance

Not committed (binary); downloaded to the measurement host's `d170/assets` under the system
temp dir. Both come from Alpine Linux v3.21, release 3.21.10, x86_64:

| file | source | bytes | sha256 |
|---|---|---|---|
| `vmlinuz-virt` | `https://dl-cdn.alpinelinux.org/alpine/v3.21/releases/x86_64/netboot/vmlinuz-virt` | 11,744,256 | `65d640f2b04cfe36a714240a966071596b19fa60a0a9652ec76ab3a67993a823` |
| `alpine-minirootfs-3.21.10-x86_64.tar.gz` | `https://dl-cdn.alpinelinux.org/alpine/v3.21/releases/x86_64/alpine-minirootfs-3.21.10-x86_64.tar.gz` | 3,490,079 | `d225c786541b5ae5ba006ef541701d9ecc7e732bd16317c08adfb93212345efa` |

The rootfs checksum matches the one Alpine publishes in that directory's
`latest-releases.yaml`; the kernel is served without a manifest checksum, so its hash above
is what this host received.

Only three files are taken out of the rootfs — `bin/busybox` and the two musl libraries it
links against. **Omitting `lib/ld-musl-x86_64.so.1` boots to `Failed to execute /init
(error -2)` followed by a triple-fault loop**, which costs a full timeout to diagnose; the
probe's `GUEST_BASE` exists to remember that.

## Two host facts that shaped the design

- ~~**No virtiofsd on the box.**~~ **Superseded by the phase-2 measurement below.** When
  phase 1 ran, no filesystem-sharing daemon was installed and the mechanism could not be
  measured at all. `/usr/local/bin/virtiofsd` is present now, root sharing was measured
  working, and the figures are in "Phase 2 — gap 1" below.
- **The Alpine `virt` kernel has no ext4 and no virtio-blk built in** — `/proc/filesystems`
  inside the guest lists only nodev entries, and `mount -t ext4 /dev/vda` answers `No such
  device`, because those drivers live in Alpine's modloop. A disk-image-based guest is
  therefore not available with this kernel, and the measurement uses an initramfs that
  carries the interpreter instead. An unprivileged `mkfs.ext4 -d` image builds fine
  (0.01 s for 8 MB), so the blocker is the kernel's build config, not privilege.

## Phase 2 — gap 1: can a caller's root be shared into the guest? **Yes, measured.**

Phase 1's list of what it does not do opens with "mount the caller's granted roots", and
called it unmeasurable because no sharing daemon was installed. It is installed now, so it
was measured. `fsshare.py` in this directory is the probe; it imports `probe.py` for the cpio
writer, the image builder, the command line and the statistics, so phase 1's figures are
undisturbed and the two sets of numbers are comparable.

**The answer.** A guest booted by `cloud-hypervisor` mounts a host directory served by
`virtiofsd`, reads a file's exact bytes and writes a file the host then sees. Both halves
were proven on the host side, not just from the guest's own claims:

| check | evidence |
|---|---|
| guest mounted the share | `/proc/mounts`: `d170share /share virtiofs rw,relatime 0 0`, `mount` rc 0 |
| guest read the known file's exact bytes | serial printed `D170-GAP1-KNOWN nonce=d892ef61e88dde93 bytes=exact`, the nonce the host wrote that run |
| guest's write is real on the host | after power-off the host found `guest-wrote.txt`, 40 bytes, content equal to the nonce marker the guest was told to write |
| read-only share refuses the write | same mount and same exact read, but the guest's write returned rc 1 and the host directory still held only `known.txt` |

The read-only case is enforced by the **daemon**, not by the mount: the guest's
`/proc/mounts` still shows `rw` while the write fails — which is what
`deploy/desktop-broker/shares.py` means by "not even the guest's root can write through it".

**Three facts that cost time, recorded so they are not rediscovered.**

- **`virtiofsd` is at `/usr/local/bin/virtiofsd` here.** The production broker calls
  `/usr/libexec/virtiofsd`, which does **not** exist on this host (checked directly). The
  flags are copied from the broker unchanged: `--shared-dir`, `--socket-path`,
  `--sandbox none`, `--cache auto`, `--announce-submounts`, plus `--readonly`.
- **A `--fs` device needs shareable guest memory.** With plain `--memory size=512M`,
  cloud-hypervisor refuses the configuration before booting anything:
  `Fatal error: ParsingConfig(Validation(VhostUserRequiresSharedMemory))` — "Using vhost-user
  requires using shared memory or huge pages". `--memory size=512M,shared=on` fixes it.
  The share is declared **at boot** (`--fs tag=...,socket=...`); no `ch-remote add-fs`
  hot-plug and no API socket are needed, which is simpler than the broker's path and is what
  a per-call path would do. The broker hot-plugs because its VM is long-lived.
- **Phase 1's kernel cannot mount virtiofs at all, and this is the trap.** With
  `vmlinuz-virt` (6.12.115-0-virt) the daemon starts, the device attaches — its log reads
  `Client connected, servicing requests` — and then the guest answers
  `mount: mounting d170share on /share failed: No such device`. `/proc/filesystems` inside
  that guest lists neither `virtiofs` nor `fuse`: Alpine ships both as modules, and the
  initramfs carried none. **Worse, the failure is silent in the obvious place:** the guest's
  own `echo > /share/file` then returns rc **0**, because it writes into its tmpfs at the
  unmounted mountpoint. Only the host-side check catches it. Any future probe here must
  verify from the host.
  The 6.12.120 kernel used below has virtiofs built in no more than 6.12.115 does: run with
  `--no-modules` it fails identically (`insmod` rc 254, mount rc 255, write rc 0 into tmpfs).
  That A/B on one kernel is what shows the **modules** are the fix, not the kernel version.
  The fix is to carry the modules: `fsshare.py` appends a second cpio archive holding
  decompressed `fuse.ko` and `virtiofs.ko` (Linux concatenates initramfs archives, so
  `probe.py`'s builder is untouched) and the guest `insmod`s both before mounting. Kernel
  **and** modules are taken from the *same* package, so their vermagic cannot disagree.

**The cost a share adds.** Four arms, interleaved call-by-call, same kernel, both images
carrying the modules so the only difference is the share itself. N = 20 per arm:

| arm | what it is | median | p90 |
|---|---|---|---|
| `vm_control` | boot → run the util → power off, `--memory size=512M` | 876.0 ms | 1120.2 ms |
| `vm_sharedmem` | the same, `--memory size=512M,shared=on` | 715.5 ms | 908.6 ms |
| `vm_share_percall` | + virtiofsd started/stopped per call, insmod, mount, read, write | 808.2 ms | 918.5 ms |

- **The share's own cost is +92.7 ms median / +9.9 ms p90**, measured against
  `vm_sharedmem` — the arm with the *same* memory backend. That is the figure a design
  should use.
- **Across-batch spread, stated so the headline is not the flattering pick.** An
  independent N = 12 batch put the same delta at **+25.8 ms** median, so the share's own
  cost is **+26 to +93 ms** per call. Either way it is a minority of the boot.
- **`shared=on` measured *faster* than the default backend** — −160 ms at N = 20 and
  −124 ms at N = 12, reproducibly — so comparing the share arm against `vm_control` yields a
  **negative** delta (−68 ms) that is an artefact of the memory backend, not a free share.
  This is why the honest comparison is against `vm_sharedmem`.
- **The absolutes here are NOT comparable with phase 1's.** This box was loaded during the
  measurement (another routine's release gate): the no-share control measured 876 ms against
  phase 1's 453.9 ms for the equivalent arm, i.e. roughly 2× slower across the board. The
  *delta* is what transfers; the absolute per-call cost remains phase 1's 453.9 ms plus a
  share cost of tens of milliseconds.

**One virtiofsd serves exactly one VM, measured.** A pool of warm daemons is therefore not
available. One daemon, two VMs in turn: the first mounted and read correctly (rc 0, 0.81 s),
the daemon was **dead** immediately after that VM powered off
(`daemon_alive_after_vm1: false`, log: `Client disconnected, shutting down`), and the second
VM hung until its 30 s timeout. So a per-call path must start its own daemon per call — which
is what the measured `vm_share_percall` arm already does, so the figure above is the real
per-call shape and not an optimistic one.

### Phase 2 guest assets — provenance

| file | source | bytes | sha256 |
|---|---|---|---|
| `vmlinuz-virt` (6.12.120-0-virt) | `boot/vmlinuz-virt` inside the apk below | 11,768,832 | `c45fdd18938a21fb3278fa79edc3794431cb49d3e52538ba7aaebb298379d1f2` |
| `virtiofs.ko.gz` | `lib/modules/6.12.120-0-virt/kernel/fs/fuse/virtiofs.ko.gz` inside the apk | 23,605 | `e1386e5c32d7f815ee161259052155ca38bae6a5cd889a0ff4d504e20334119e` |
| `fuse.ko.gz` | `lib/modules/6.12.120-0-virt/kernel/fs/fuse/fuse.ko.gz` inside the apk | 128,877 | `7fee56d54fe5735a8fbec409955e683604495541111d1b1a0e5fcfd81ee4a938` |

All three come out of one package,
`https://dl-cdn.alpinelinux.org/alpine/v3.21/main/x86_64/linux-virt-6.12.120-r0.apk`
(40,494,692 bytes), the `linux-virt` version Alpine v3.21's `APKINDEX` carried when this was
measured. Taking the kernel from the same package as the modules is deliberate: the
repository had moved to 6.12.120 while phase 1's on-disk kernel was 6.12.115, and modules
from one will not load into the other. Not committed (binary); unpacked to
`/tmp/d170/assets/virt-6.12.120-0-virt/`.

## Phase 2 — gap 2: can a UTIL CALL run in the guest on the caller's data? **Yes, measured.**

Gap 1 proved a caller's directory can be read and written through virtiofs, with no util
involved; phase 1 proved a util runs in the guest against a payload BAKED INTO THE IMAGE, which
says nothing about a caller's data. `fsshare.py call` is both halves at once, and that
composition is what a per-call path needs — an image rebuilt per call would pay phase 1's whole
build cost again, so the image must carry no call-specific bytes at all.

Measured 2026-12-05, one run, `python3.12 deploy/d170-microvm/fsshare.py call`:

| claim | evidence |
|---|---|
| the share mounted in the guest | `D170_MOUNT_RC=0`, both modules `insmod` rc 0 |
| the util RAN in the guest, exit 0 | `D170_UTIL_RC=0` |
| its INPUT came through the share | the image's baked payload is EMPTY (`b""`); the util's argument is `/share/call-input.json`, written by the host |
| its OUTPUT came back through the share | the host read `call-stdout.txt` after power-off: `d170-gap2-1a9ff39e326ac248` |
| the answer is not stale or echoed | the input carried a per-call nonce, and the guest's answer equals what the SAME util prints for the SAME bytes under the host interpreter (`host_control.exit = 0`) |
| cost | boot wall 1.17 s for the whole call, on a loaded box |

So the end-to-end shape of a selected call is demonstrated: host writes the call's input into a
shared directory, one guest boots with that directory served by its own virtiofsd, the util runs
inside against the real path, and its stdout returns as a file. No `src/rsched` code path is
involved yet — that is still the integration gap below.

### What gap 2 still does NOT answer

- **One util, one argument, one small file.** `json get` is a pure parse; a util that opens a
  network socket, needs a secret in its environment, or writes several files was not tried.
- ~~**stdout only.** The exit code travels on the serial console, not through the share~~ —
  **closed by gap 3 below.**
- **No integration with `sandbox.policy_for_ctx`'s per-call root composition** — the share is
  one directory the probe made, not the caller's read/write root SET.
- The gap-1 caveats below all still apply, unchanged, to this arm.

## Gap 3 — does a call's WHOLE RESULT come back through the share? **Yes, measured.**

`fsshare.py result` — the gap-2 arm plus the rest of a call's result. Gap 2 left the exit code
on the serial console and had tried no payload larger than that console's capped tail; both
matter for a per-call path, because a caller branches on the code and an observation-sized
stdout is the ordinary case. The serial console cannot serve either: it is a debug channel,
lossy under pressure, read by the host as ONE capped string, and shared with every kernel
message the guest emits. A file in the share has none of those properties — it is the same
object the caller already reads its stdout from.

The guest writes four files beside its stdout: `call-rc` (the util's exit status, as data),
`call-big-stdout.txt` (a payload generated IN THE GUEST, so what is proven is what survives
travelling OUT), `call-bytes` (what the guest believes it wrote, so a truncated share is
distinguishable from a util that printed less) and `call-done` LAST, after `sync` — without it
a crashed guest and a finished one look identical from the share. A deliberately FAILING call
runs too, because "the code came back" proved only for success is proved for the case that
needs it least.

**Measured 2026-12-06, twice, both `passed: true`:**

| payload | boot | bytes on host | guest's own count | content | util rc | failing rc | done |
|---|---|---|---|---|---|---|---|
| 256 KiB | 0.95 s | 262,144 | 262,144 | all expected byte | 0 | 2 | yes |
| 4 MiB | 1.01 s | 4,194,304 | 4,194,304 | all expected byte | 0 | 2 | yes |

The exit-code file also AGREES with the serial line in both runs, so the new channel is not
merely present — it says the same thing the old one did. The 4 MiB payload is three orders of
magnitude past the console tail the host keeps (4,000 chars), which is the point of the arm.

**One host fact this cost, and it is a trap for anything written for this guest:** the
initramfs mounts no devtmpfs, so there is **no `/dev/zero`** — a `dd if=/dev/zero | tr`
pipeline wrote ZERO bytes and still exited 0 through the pipe, reporting a working share as a
broken one. The payload is written by the guest's own interpreter instead (the same one that
runs the util, so no new dependency).

### What gap 3 still does NOT answer

- **stderr is carried but not stressed.** A failing call's stderr comes back as a file; a large
  or interleaved stderr was not tried.
- **One share still** — in THIS arm. The per-call ROOT SET it named as the integration gap is
  **closed by gap 5 below** (several shares per call, each its own daemon and device, composed
  by `sandbox.policy_for_ctx` and read out of `sandbox.wrap`'s own jail spec). With gaps 1-5
  measured, every technical question this prototype set itself is answered: the boot, the
  caller's data in and out, the whole result as data, a per-call credential, and the real root
  composition with its rights split. What remains is the **engine seam** — a `src/rsched`
  change, and so a decision rather than a probe.
- **Nothing here is a code path.** `src/rsched` is still untouched and imports none of this.

## Gap 4 — does a util that NEEDS a secret get THIS call's secret, and not the run's others? **Yes, measured.**

Gaps 1-3 proved the mechanics; none of them touched the reason the operator chose per-call
micro-VMs over the jail — *"dissolves the credential-visibility class structurally"*. A jail
shares the host's environment, so every util a run calls can read every secret that run holds.

`fsshare.py secret` boots one guest for one call. The secret is written as a file **into that
call's share only** (`call-secret.env`, mode 600), the guest sources it with `set -a` — so the
value never becomes a process argument — and the util (`secret_util.py`, shaped like a real one:
`os.environ["D170_SECRET"]`) prints a **digest**, never the value.

Measured 2026-12-06, **twice with different random secrets** (`passed: true` both times; boot
1.56 s on the second), all ten checks green:

| check | why it cannot pass by accident |
|---|---|
| `digest_matches_host` | the guest's sha256 equals the host's for the value it wrote (42 bytes) — an empty or truncated arrival gives a different digest, so presence alone fails it |
| `length_matches_host` | the byte count agrees too |
| `declared_present_in_guest` | the util really read it from its own environment |
| `undeclared_absent_in_guest` | the host held a SECOND name, `D170_UNDECLARED_SECRET`, in its own environment for the whole boot and did **not** put it in the share; the guest's `scan` listed `['D170_SECRET']` and nothing else. **This is the half a jail fails** |
| `value_absent_from_serial` | the value appears nowhere in the serial output the host records |
| `value_absent_from_stderr` | nor in the hypervisor's stderr |
| `value_absent_from_host_cmdline` | nor in the assembled `ch_cmd`, which anything that can read `/proc` can read |
| `mount_ok` · `util_succeeded` · `done_marker` | the call actually ran and completed rather than being caught mid-write |

`probe._run` gained an optional `env=` (default None — every earlier caller unchanged) purely so
the host can hold the undeclared name while the guest runs; without that the selectivity check
would be vacuous.

### What gap 4 still does NOT answer

- **The delivery is a file the host wrote, not the engine's secret store.** Nothing here reads
  `secrets.json` or the engine's injection path, and the per-call share is deleted by the
  probe's own workdir policy rather than by a managed lifecycle. Zeroing, mode on the host side,
  and what happens when a call dies mid-flight are unaddressed.
- **One secret, one name.** A real call can declare several; nothing was measured about many.
- **The guest runs as root and the file is world-unreadable only by mode.** A multi-tenant guest
  (two utils in one VM) would need more than that, and this probe never puts two there.
- **Still not a code path.** `src/rsched` imports none of this.

## Gap 5 — is a call's WHOLE ROOT SET mountable, with the ENGINE composing it? **Yes, measured.**

Gaps 1-4 each mounted ONE directory the probe made itself. The integration gap every one of
them named was the per-call root set: several shares per call, each its own daemon and device,
composed by `sandbox.policy_for_ctx` rather than by a probe. `rootset.py` closes it.

Three things change at once here, which is why it is not "gap 1, four times":

- **Several devices per boot.** A virtio-fs device is vhost-user, so each root needs its own
  daemon, its own socket and its own `--fs tag=` — the guest mounts by tag. Nothing before this
  booted a guest with more than one.
- **The rights split is the point.** A policy's read roots and write roots are different sets,
  and the claim worth proving is not "the guest sees the roots" but "the guest sees each root
  with the rights the policy gave it". `virtiofsd --readonly` can enforce it per daemon.
- **The set is not the probe's to invent.** `rootset.py` builds a real `SandboxPolicy` through
  `sandbox.policy_for_ctx` (over the ctx stand-in the engine's own suite uses) and then reads
  the mount spec out of `sandbox.wrap` itself — the `ro`/`rw` lists in that JSON are literally
  what Landlock is told to enforce today. `compose` prints that set without booting anything,
  so probe-versus-engine drift is one cheap call to check. The spec is consulted for each
  granted root's RIGHTS, not for the list of paths: the toolchain it also carries is the host's
  interpreter tree, which the guest brings for itself.

Measured 2026-12-07, three arms, `passed: true` in every one:

| arm | what it boots | result |
|---|---|---|
| default | 2 devices (1 rw, 1 ro) | all four clauses green, boot 2.2 s |
| scale | **5 devices** (3 rw, 2 ro) | all four clauses green, boot **3.54 s** — five daemons, five mounts, one guest |
| **negative control** | the directory that had just REFUSED the write, handed in as a **write** root | the same guest write **succeeded** (exit 0, file on the host) |

The verdict has four clauses and each is built so it cannot pass by accident:

| clause | why it cannot pass by accident |
|---|---|
| `every_root_mounted` | one `mount -t virtiofs <tag>` per share exited 0 inside the guest |
| `every_root_read_its_own_bytes` | each root was seeded with **tag-specific nonced** content, so a share that mounted a different root than its tag names cannot pass as that root |
| `write_roots_took_the_write` | the guest's write exited 0 **and the host reads back what it wrote** — a write that lived only in the guest's page cache is not a success |
| `read_only_roots_refused_it` | non-zero in the guest **and** nothing on the host afterwards |

`had_both_kinds` is asserted too: an arm with no read-only root could not have tested the
refusal at all, and would have passed the other three clauses while proving nothing about
isolation.

**The negative control is what makes the refusal mean something.** A read-only root refusing a
write could be the directory, the guest, or a mount that silently failed open. So the third arm
handed `gap5-roots/r1` — the very path that had just refused — back in as a *write* root: the
identical guest script's write then exited 0 and the host found the file. The refusal tracks the
rights, not the path.

## Caveat 1 — the own-dir carve: can it be expressed in a guest? **Yes, and more cleanly than in the jail.**

Ordered by the operator (2026-12-07): *"Build the REMAINING CAVEATS first, no engine change yet:
the own-dir carve, the daemon count at scale, and the guest uid — each is a measurable probe and
each is a real blocker for a live path"*. `ownshare.py` answers the first.

### The reframing, which is the whole finding

Landlock needs a third rights class — `ls`, list-only — because it can only ADD rights to a tree
that is already there: the routine dir exists, a rule on it grants read beneath the whole thing,
and there is **no deny rule** to carve `runs/` back out. So the engine mounts the dir list-only
and enumerates every child that may be read (`ownseal.mount_own_dir`, D179/D207).

A guest has no such constraint, because its filesystem is **constructed rather than restricted**.
The routine dir need not be mounted at all: an empty directory is created in the guest and each
admitted child is mounted at its own path inside it. Then

- a sealed child is **ABSENT rather than denied** — no inode to reach, so no rights question;
- the list-only class is **unnecessary**: the guest's listing of the parent IS the admitted set,
  because nothing else was ever attached;
- rights are per daemon, which is all virtiofs offers and all that is needed once each path is
  its own share.

### What the carve actually costs (measured from the engine's own predicates, 32 routines)

`ownshare.py carve` reads `ownseal.readable_children` / `writable_children` and
`rundepth.readable` — the live predicates, not an estimate:

| | shares a per-path carve needs |
|---|---|
| minimum | **17** (do-my-taxes) |
| median | **29** |
| maximum | **46** (self-audit: 27 ro + 18 rw + 1 runs) |

So the caveat's own guess — "may need one share per admitted child, which multiplies the daemon
count" — is right in kind and the figure is 17-46 **per call**, before the granted roots of gap 5.
That is the real blocker, and it belongs to the second caveat (the daemon count at scale).

### The file-children problem, and the one shape available

virtiofs shares a **directory**, so a read-only FILE child cannot be a share of its own — and
every routine has 5 to 15 of them (`main.md` and `routine.yaml` in all 32, `tuning.yaml` in 22,
`LEDGER.md` in 32, plus per-routine prose). This container has **no capabilities at all**
(`CapEff: 0000000000000000`), so there is no bind mount and no mount namespace to assemble a view
with. What works is **hardlinks**: the file children are linked into one directory served
`--readonly` as a single extra share (`assembled-files`).

**That design is dangerous in exactly one way, and the probe proves both halves of it.** A
hardlink is the same inode as the routine's own `main.md`, so a write through it would not merely
leak a read — it would rewrite the recipe of a live routine. Measured:

| arm | assembled share | guest's overwrite | host's `main.md` |
|---|---|---|---|
| the design | `--readonly` | **refused** (exit 1) | **unchanged**, `st_nlink` 2 |
| **negative control** (`--unsafe-assembled-rw`) | writable | **succeeded** (exit 0) | **`CORRUPTED`** |

The control is why the first row means something: without it, "the file survived" could equally
mean the guest's write never happened. It did happen, and `--readonly` is what stopped it.

### The verdict's clauses, 2026-12-07 (8 devices, boot 1.94-2.35 s, reproduced four times)

| clause | why it cannot pass by accident |
|---|---|
| `every_admitted_mounted` | one `mount -t virtiofs <tag>` per admitted child exited 0 |
| `each_read_its_own_bytes` | every share seeded with **tag-specific nonced** content, so a share that mounted a different child than its tag names cannot pass as that child |
| `rights_held` | a writable child took the guest's write AND the host read it back; a read-only one refused it AND left nothing behind |
| `every_sealed_name_absent` | `test -e` on each left-out path returned non-zero IN the guest — absent, not denied |
| `no_sealed_content_in_the_guests_output` | the sealed child's own nonced marker appears nowhere in the whole serial log: the bytes never travelled, which is what a seal is for |
| `assembled_files_survived_the_overwrite` · `overwrite_refused_in_guest` | the hardlink pair above, with the control inverting both |
| `listing_is_exactly_the_admitted_names` | the assembled parent's `ls -A` equals the admitted set — this is the clause that replaces Landlock's list-only class |
| `had_both_rights_classes` | an arm with only one class could not have tested the split at all |

A correction the probe forced, worth recording: **only `runs/` is sealed outright.** The recipe
(`main.md`, `stages/`, `tuning.yaml`), `routine.yaml`, `LEDGER.md` and the dot-stores are admitted
**read-only**, not withheld — `ownseal.sealed_names` is the *write* seal, and with
`recipe_unlocked` three of those names move from read-only to writable. A carve that mounted
everything read-write would pass a two-class test while destroying the seal that protects a
routine's own recipe, which is why the fixture carries all three classes.

### What caveat 1 still does NOT answer

- **It is not the engine's call path.** `ownshare.py` asks the engine to CLASSIFY the children and
  then mounts them itself; no `src/rsched` code calls any of this, as ordered.
- **The daemon count it implies is the next caveat, not this one.** 17-46 shares per call for the
  own dir alone, on top of gap 5's granted roots.
- **A fixture routine dir, deliberately.** A probe must never hand a guest write access to a
  routine the daemon is serving, so the fixture is built to the real shape and the real predicates
  classify it — but it is not a live routine's dir, and a routine with unusual children may carve
  differently.
- **Hardlinks are same-filesystem only**, and the assembled directory must be rebuilt per call (a
  file replaced on the host keeps the old inode in the assembly — a staleness window nothing here
  measures). A routine dir on a different filesystem than the scratch dir would need a copy
  instead, which is a different design with its own cost.
- **A NEW top-level child created during a call is invisible**, exactly as in the jail: the share
  set is composed at boot. The jail has the same limitation for the same reason (a Landlock rule
  needs an inode).
- **Nothing about uid mapping** — the third caveat, measured separately.

### What gap 5 still does NOT answer

- **It is not the engine's own call path.** `rootset.py` asks the engine to COMPOSE the set and
  then mounts it itself; no `src/rsched` code calls any of this, and the seam that would is a
  decision rather than a probe — the engine would begin importing a per-call VM path.
- **The own dir is not carved.** The engine mounts a routine's own dir child-by-child with some
  children sealed (`ownseal`, D179/D207) and a third rights class (`ls`, list-only) that
  Landlock has and virtiofs does not. This arm mounts the GRANTED roots and leaves the own dir
  out; expressing that carve over virtio-fs tags is unsolved and may need one share per
  admitted child.
- **Five is not many.** Five daemons cost 3.54 s of boot on an otherwise-busy box; a real
  routine can hold more roots than that, and nothing here measures where the device count or
  the daemon memory starts to hurt.
- **Rights are per DAEMON, so the guest's own uid is still unaddressed.** As in gap 1, the
  guest runs as root and host files come out owned by uid 1000; `--readonly` is the only
  narrowing used, and a per-call path serving a caller-named root should re-examine
  `--sandbox none` too.
- **Private stores are not exercised.** `sandbox.wrap` subtracts every util-declared private
  store from the wholesale root mount and re-admits only the declarer's own; this arm composes
  with `fs_paths=()`, so that narrowing is in the spec it reads but never put to a guest.

### What gap 1 still does NOT answer

- **Nothing here is a code path.** `src/rsched` is untouched and imports none of this, as in
  phase 1. No integration with `sandbox.wrap`'s per-call root composition was attempted.
- **One share, one directory, one small file.** A real call gets the run's whole read and
  write root set — several shares per call, each its own daemon and device — and the cost of
  *N* shares per call was not measured. Nor was throughput through the share (large files,
  many files, a `uv` cache), only that a read and a write work.
- **Mount options and identity were not explored.** The share mounted with the daemon's
  defaults; the guest ran as root and the host file it wrote came out owned by uid 1000.
  How a util's writes should map to the caller's uid is not settled here.
- **`--sandbox none` was copied from the broker, not justified.** It is what production uses,
  but a per-call path serving a *caller-named* root should re-examine whether the daemon
  itself ought to be sandboxed.
- **Concurrency with shares was not measured.** Phase 1 measured 24-way concurrency without
  shares; each concurrent call now also brings a virtiofsd process, whose memory and
  scheduling cost is unknown.

## Reproducing

`probe.py` is stdlib-only and runs under the host interpreter. Fetch the two assets to
`$TMPDIR/d170/assets/` as `vmlinuz-virt` and `alpine-minirootfs.tar.gz`, then:

```
python3.12 deploy/d170-microvm/probe.py checksums
python3.12 deploy/d170-microvm/probe.py image       --util-main <lib>/utils/json/main.py
python3.12 deploy/d170-microvm/probe.py boot        --util-main <lib>/utils/json/main.py
python3.12 deploy/d170-microvm/probe.py measure -n 25 --memory 512M \
                                                 --util-main <lib>/utils/json/main.py
python3.12 deploy/d170-microvm/probe.py footprint   --util-main <lib>/utils/json/main.py
python3.12 deploy/d170-microvm/probe.py concurrency --parallel 1,4,8,12,24 \
                                                 --util-main <lib>/utils/json/main.py
```

For phase 2, `fsshare.py` (also stdlib-only, imports `probe.py`) needs the matched kernel and
modules unpacked to `$TMPDIR/d170/assets/virt-6.12.120-0-virt/` from the `linux-virt` apk
named in the provenance table above — `vmlinuz-virt`, `virtiofs.ko.gz`, `fuse.ko.gz`. Then:

```
python3.12 deploy/d170-microvm/fsshare.py info                 # what the guest kernel can do
python3.12 deploy/d170-microvm/fsshare.py share                # read-write: guest reads + writes
python3.12 deploy/d170-microvm/fsshare.py share --readonly     # the write must be refused
python3.12 deploy/d170-microvm/fsshare.py share --no-modules   # reproduces the "No such device" negative
python3.12 deploy/d170-microvm/fsshare.py cost -n 20           # the cost a share adds
python3.12 deploy/d170-microvm/fsshare.py result               # gap 3: the whole result back
python3.12 deploy/d170-microvm/fsshare.py secret               # gap 4: a secret, per call only
python3.12 deploy/d170-microvm/fsshare.py result --result-bytes 4194304   # ...and a 4 MiB one
python3.12 deploy/d170-microvm/fsshare.py call                 # GAP 2: a util call over the share
python3.12 deploy/d170-microvm/rootset.py compose              # gap 5: the engine's root set, no boot
python3.12 deploy/d170-microvm/rootset.py mount                # GAP 5: every root, one device each
python3.12 deploy/d170-microvm/rootset.py mount \
    --roots-write /a --roots-write /b --roots-read /c          # ...with the roots a real call holds
```

`share` exits **1** when its verdict fails and 0 when it passes, so it is usable as a check;
`--quiet-json` drops the serial log from the report, which is otherwise included in full as
the evidence. `cost` writes `fsshare-results.json` beside the images.

`measure` also writes `results.json` beside the images. A successful boot prints `d170` on
the guest's serial console — that string is the util's real answer to
`get <payload> name`, so it is the proof the guest ran the util rather than the proof that
a VM started.

## What this prototype does NOT do

Each of these is work a real implementation must do, and **every one of them can only make
the VM arm slower than measured**. The figures above are a floor, not an estimate.

1. ~~**Mount the caller's granted roots.**~~ **DONE — gaps 1 and 5.** Phase 1's guest saw one
   payload file baked into its image. Gap 1 measured the virtiofs mechanism (+26 to +93 ms
   per call for one share) and **gap 5 mounted a whole engine-composed root set** — one daemon
   and device per root, rights split enforced per daemon, 5 devices booting in 3.54 s. What is
   still not done is the ENGINE doing it: `probe.py` and `rsched` alike still call none of this,
   and the routine's own dir is mounted by neither (its `ownseal` carve has no virtiofs
   expression — see "What gap 5 still does NOT answer").
2. ~~**Inject declared secrets.**~~ **DONE — gap 4**, for one declared name: the secret travels
   as a mode-600 file in that call's own share, sourced with `set -a`, absent from the serial
   console and from `ch_cmd`, and an undeclared name the host held throughout was invisible to
   the guest. What is NOT done is the engine's side: nothing reads the real secret store or
   `utils_run._child_env`, several names at once are unmeasured, and the share's lifecycle is
   the probe's workdir policy rather than a managed one.
3. **Capture stdout/stderr as the engine does.** The arm reads the serial console, which
   mixes kernel messages with the util's output and has no second stream. The engine writes
   the two separately and spills large output to `.util_outputs/`.
4. **Honour a timeout or an abort.** `utils_run` kills a process group on deadline and on
   abort; the probe only has the hypervisor's own exit.
5. **Rebuild images when anything changes.** The 37 MB image was built once, taking seconds.
   A library whose utils change, whose dependencies are resolved by `uv` per util, would
   need an image cache with invalidation — none of which is measured.
6. **Install any util's dependencies.** The workload util declares none. A util with PEP 723
   dependencies needs `uv` and its cache in the guest, which is both more image and more
   cold-start work.
7. **Share any page cache between calls.** The ~243 ms in-guest interpreter start is paid
   in full by every call, by design: that is what per-call isolation means.

Two further caveats about the numbers themselves: the host was otherwise idle apart from
the daemon, so contention is understated; and the `jail` arm wraps the command with a
representative root set rather than a live `RunContext`'s, so a real jail launch composes
slightly more work than 65 ms reflects.
