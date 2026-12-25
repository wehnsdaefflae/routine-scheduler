# Util sandboxing — the trust boundary around code execution

A run executes code three ways, and all three land in the same jail: a **global util** (the
shared library), a **script** (the routine's own `scripts/<name>.py` helper) and — for the
one-off, behind the `shell` capability — the **`shell` action**. "Util" below names the
common case; every rule stated for a util holds for the other two, with the per-callable
differences noted where they matter. The engine
enforces its capability boundaries at the action layer (`read_file` is jailed to the
routine's roots, `write_file` to its write roots) — but a util is a real subprocess, and
without its own boundary it would run with the daemon user's full filesystem and network
access. The demonstrated bypass: `read_file` on a path outside the roots is rejected, yet
`gu page-fetch file:///same/path` returned it — any util could read anything (including
`~/.config/routine-scheduler/secrets.env`) and any network-capable util could exfiltrate
it after a prompt injection.

Every util subprocess therefore runs inside a **Landlock jail** (the kernel LSM,
unprivileged, inherited by all descendants — a util shelling out to `gu <sibling>` stays
jailed) plus **scoped secrets injection**. Three cooperating layers:

- `rsched/sandbox/landlock.py` — the kernel binding and the child wrapper. The wrapper runs as
  `python landlock.py '<spec>' -- uv run --script …`, applies `no_new_privs` + the
  ruleset, then execs the util in place. It is **always strict**: if the jail can't close
  it exits 97 and the util never runs — degradation is decided daemon-side, never in the
  child. (Hand-rolled stdlib ctypes on purpose: the PyPI `landlock` package is dev-status
  and lacks the ABI-4 network rules; evaluated 2026-07-17.)
- `rsched/sandbox/sandbox.py` — the policy layer: derives the visible filesystem from the run,
  decides strict/permissive/off, assembles the spec, wraps the command.
- `sandbox.toolchain` (same file) — the HOST paths every jailed command gets whatever the routine
  was granted (the system trees it needs to execute, temp space, the HOME-scoped toolchain),
  plus `mounted_roots`, the ONE reading of "can a command under this policy reach that path
  at all?". It is deliberately wider than the real ruleset and never narrower, because its
  only consumer is a diagnostic that says a path was outside the jail: a false accusation
  sends a reader after the wrong repair, a missing note costs nothing.
- `rsched/sandbox/jailnotes.py` — what the jail decided, as the fields a call's observation
  carries: the refused run dirs and the depth, the unstat-able granted roots that were
  dropped, and `blocked_paths` — the paths a FAILED call NAMED that exist on the host and no
  mounted root covers. The last one exists because Landlock has no diagnostics: a refused
  read raises EACCES with the path and no reason, so "the jail does not contain this" is
  indistinguishable from "its permissions forbid it", and a run that just wrote the file
  concludes neither and doubts the path instead.
- `rsched/engine/actions/pathecho.py` — the other half of that confusion, and the more common one: a
  RELATIVE action path can resolve into a granted root rather than the working directory
  (`paths.resolve_rel(prefer_existing=True)`), and the observation used to echo the relative
  string back unchanged. A util is launched with the working directory as its cwd, so the same
  string then resolves somewhere else and the util reports the file MISSING — a
  `FileNotFoundError` that is not a jail denial at all. Every file action now names the
  absolute path whenever it left the working directory.
- `rsched/execution/utils_stage.py` — WHERE a util candidate is when its selftest runs (F584/D161):
  staged in the library under a throwaway `staging--<name>-<pid>-<token>` slug and installed
  at `utils/<name>` only on green, so no routine's `gu <name>` reaches an untested script.
  Staged inside the library on purpose — the jail mounts `libraries_home`, `gu` resolves
  siblings from it, and the candidate's own header is what `util_needs` reads there, so the
  selftest gets the real siblings, secrets, `net:`/`fs:` terms and verb scope.
- `rsched/execution/utils_run.py` — the dispatch seam: every `run_util` call (the `util` action,
  the vision fallback, `write_util` selftests, the web Library editor's selftest, the
  machine-queue reader and the Settings → Machines probe) takes a `SandboxPolicy` and
  builds the scoped environment (`rsched/execution/childenv.py`). Its two
  siblings pass the SAME policy through the same `sandbox.wrap`: `rsched/execution/scripts.py`
  (`fs_roots=True`, the script's declared `net:`, its declared secrets) and
  `rsched/execution/shellrun.py` (`fs_roots=True`, network open, **no secret at all** — a shell
  command declares nothing, so `scoped_env(set())` scrubs the whole store out of its
  environment). `scoped_env` also forces `PLAYWRIGHT_SKIP_BROWSER_GC=1`
  (`childenv.with_browser_gc_off`): the jail hides the other environments' `.links` targets, so a
  jailed `playwright install` would read every other build as unused and delete it.
  The `shell` action was a reserved util until 0.287.0 and that util
  declared `fs: roots` + `net: outbound`, the widest terms available — so its
  intersection term was already a no-op and the promotion to an action kind left the
  jail byte-for-byte where it was. What changed is only what can GENERATE the call: a
  gated kind is projected out of the schema, where `capabilities.utils` was an exception
  list that gated 6 of 114 utils.

  The three kinds compose three different jails and run ONE process: `process.run_jailed`
  — own process group, ended SIGTERM-first at the deadline (`procgroup.terminate`: every
  member gets up to 30 s to exit before SIGKILL, so a `uv run` grandchild dies with its
  deadline instead of holding the engine turn open forever and a git inside a util still
  deletes its `index.lock`) and ended the same way the moment its run is aborted,
  tempfile capture read through `captured_output.read_capped` at a single 1 MB envelope,
  and whatever was printed before the group ended is kept. The abort needs the runner's
  help because the group's own session keeps both of the daemon's abort signals away from
  the command: the wait asks the run's abort check (`RunContext.aborted` — the flag the
  engine's SIGTERM handler raises, or a child run's kill) every quarter second. Before it
  did, the daemon SIGKILLed the engine while it waited; the command ran on with no deadline
  at all, since its deadline had been that wait. The SIGKILL that follows the grace
  does not depend on the engine living through it either: `procgroup.terminate` arms a
  backstop in a session of its own that delivers it if the engine is killed first.
  Hand-copying it cost both of the other two a protection: the script kind ran a plain
  `subprocess.run` with no process group; the shell kind read its whole capture tempfile back
  into the daemon's memory — the failure its own comment said the spool file prevented.

## What a util can see

Derived from the RUN's permissions, per dispatch — the policy is rebuilt from the run's
EFFECTIVE roots (config `fs_*_roots` plus this run's one-time fs grants) on every util
call, so a mid-run fs grant answered on the Decisions page applies from the very next
call, live run included:

- **read+write** — the routine's own dir, its `fs_write_roots`, `/tmp` + `/var/tmp` +
  `/dev`, and tool state: `~/.cache` (uv script envs, playwright browsers),
  `~/.local/share/uv` (managed pythons), `~/.local/state`, `~/.claude` + `~/.claude.json`
  (the claude CLI's session state — used by independent CLI utilities).
- **read+execute** — the routine's `fs_read_roots`, the util library itself, the system
  trees (`/usr /bin /sbin /lib* /etc /opt /run /sys /proc /var/log`), the daemon's venv,
  `~/.local/bin` (uv on host installs), and the git/gh identity files (`~/.gitconfig`,
  `~/.config/git`, `~/.config/gh`) so git-workflow utils can still push.
- **invisible** — everything else. In particular the daemon user's HOME:
  `~/.config/routine-scheduler` (config + the central secrets store), `~/.credentials`,
  `~/.ssh`, browser profiles, other apps' data. `~/.ssh` stays invisible even for the
  remote-machine feature: a bound machine's private key comes from the Secrets store, never
  from disk, and reaches only a util that DECLARES those vars — the reserved `remote` util
  and, transitively, any util whose `calls:` line names it — one call tree, one env, so a
  sibling that names a credential-carrying util inherits its credentials and must be gated
  with it — see [remote-machines](remote-machines.md).

  Invisible **because no grant covers them**, not because the jail knows their names: the jail
  mounts what the run was granted, so a routine granted one of those directories as a folder
  root sees it like any other util root. `fsroots.NEVER_GRANTABLE` is what makes that grant
  impossible — and it was enforced on ONE path, a run's runtime access request, leaving the
  operator's own Filesystem-roots panel wide open. The list names the credential FILES
  (`secrets.env`, `secrets.d/`, `connections.json`, the push key, `.mounts/`), resolved in the
  config dir this instance actually loaded, plus `~/.credentials` and `~/.ssh`; the config dir
  itself stays ungrantable by containing them, while `config.yaml` — ordinary settings, no
  credential — is grantable on its own, which is what the guard's narrow-it advisory asks for
  (D169). It is now refused at the PATCH edge, and a
  file that already carries one is REPORTED by the config loader rather than silently stripped:
  two live routines audit and export the server's own configuration as their job, and a root
  that vanished from under their next run would fail them with nothing naming the cause. A
  routine still listing one says so on its page and in `rsched validate`. Both checks look at
  a root when it is GRANTED; the jail opens it when a util RUNS, following symlinks. So
  `sandbox.wrap` asks once more at assembly and DROPS (with a logged warning) any root whose
  written form names no store but whose resolved form does
  (`fsroots.reaches_store_only_through_a_link`) — a link planted after the approval. A root
  that names a store openly stays mounted, for the reason above.

  **What resolving a root COSTS, since the guard has to do it.** The comparison is made against
  the written form AND the resolved one, so every guard question opens a path — microseconds
  locally, a network attribute fetch on a `fuse.sshfs` root. Measured over a whole registry scan
  with the kernel's fuse attribute cache expired: four such roots cost 452 ms of the scan's
  459 ms of resolution, against 0.7 ms for the busiest local path asked eleven times. So the
  LIST is resolved at once (`rootresolve.resolve_many`, a bounded thread pool — these are
  network waits, which overlap) rather than one entry at a time, and the wall time becomes the
  slowest single root instead of their sum. Nothing about the answer changes. Two cheaper-looking
  fixes are deliberately NOT taken, both because they were measured: deduplicating the calls buys
  2 ms of that 459 (the expensive paths are each resolved once), and caching a resolution for the
  life of the process would have to be invalidated by stamping the same network path — the cost
  being avoided — while the kernel's own attribute cache expires anyway, so the slow resolution
  recurs in steady state rather than being a boot-time price.

  **A root the kernel cannot stat at all** (a dead or flaky mount returning `EIO`) is the other
  thing assembly can meet, and it used to cost the run everything: every granted root was
  resolved while the jail was composed, in five separate places, so one broken mount aborted the
  launch of EVERY util in the run — including `sandbox-inspect`, which takes no path argument and
  opens nothing under it. That is the proof the failure was composition, never the util's work
  (R2260). Composition is now total, decided by one probe (`sandbox._unreadable`), and the two
  halves are deliberately asymmetric:

  - a **read** root that cannot be stat'd is **dropped** from that call's jail, with a warning
    naming the path and saying it was dropped. A util that genuinely needed it then fails on its
    own merits — a true statement about that util instead of a false one about the whole tool
    surface.
  - a **write** root that cannot be stat'd **refuses the call** (`SandboxRefusal` naming that
    root). Dropping a dead read root costs the run a read it can discover it lost; dropping a
    dead write root means a write lands nowhere it was meant to.

  Both halves are also named in the RUN's own observation (`dead_fs_roots`, on the `util`,
  `script` and `shell` kinds), because the log is the operator's surface: a run told nothing
  would reason from a jail it believes it has. A root that merely **does not exist** is not this
  case — write roots are created, missing read roots warned about once (above).

Known tradeoffs, accepted and documented: `/proc` is readable (headless chromium needs
it), so keep secrets out of the daemon's environment — the compose file already prefers
file-based credentials; `~/.config/gh` is readable so utils can push over the gh
credential helper — treat the gh token as toolchain-grade, like the claude session.

## Network — a per-util declaration

The docstring header (the util's only machine-read surface) declares network need:
`net: outbound` (TCP unrestricted) or `net: none` (ALL TCP bind+connect denied, Landlock
ABI ≥ 4). **Undeclared = none — fail closed**; `header_problems` rejects a new util
without the line. Landlock cannot restrict UDP/ICMP today: the network boundary is
TCP-only — honest, not oversold. It also cannot restrict a *destination*: the rules are
per-port, and the spec carries `net` as a bool, so `outbound` means the whole internet. A
capability that must egress a particular way — `darknet`, which has to reach Tor and nothing
else — gets that property from the util's own code, not the kernel (see
[darknet](darknet.md)).

That bool is the widest hole left in this boundary, and it is not theoretical: the engine
container shares a docker network with the headful Chrome sidecar, whose DevTools port (9222)
and noVNC screen (6080) have no authentication of their own — by design, because neither
protocol has any. `browser-session` is a RESERVED util behind the `browser-sessions`
permission, but the gate is on the action, not on the socket, so every `net: outbound` util
and every `shell` command reaches those ports directly. Closing it needs `net:` to carry a
destination term (an allowlisted port set, which Landlock ABI 4 does express) so that
reaching the browser becomes a declaration only the reserved utils make; until then the
boundary around a signed-in browser is the docker network, and the deployment has to put
something in front of the port. The agent-desktop sidecar is reachable the same way and is
fronted the same way — and since every desktop-holding routine has ITS token, the broker does
not trust the token to say who is calling: identity and folder mounts are proved by a file
the caller's own jail writes ([desktop sessions](desktop-sessions.md)). Sibling calls resolve transitively: `util_needs` walks
the `calls:` graph, so a util calling a `net: outbound` sibling gets (and needs) the open
network, and inherits the sibling's declared secrets. A call the ENGINE makes may narrow that
for itself and never widen it (`run_util(offline=True)`): read_file's document conversion runs
`doc-read`, whose `calls: vision` makes the tree outbound for `--ocr` alone, and the engine never
passes `--ocr` — so it parses an untrusted PDF with TCP denied, its dependencies installed in the
net-open prewarm like any `net: none` util's.

### Which calls deserve MORE than the jail — the selected profile (D170 phase 2)

The jail is the default for every call and stays so. Above it there is one authorized
escalation, decided 2026-11-27: *"a VM is used for calls with an untrusted-input or
model-authored-code profile. The measured cost is affordable for a few calls per run and is
not for all of them."* `sandboxprofile.py` is that selection and the per-call decision;
`microvm.py` is the launch. An unselected call is composed exactly as before.

The criterion is **net AND no credential of any kind**, and the reason it is not simply "the
call touches the network" is arithmetic. A micro-VM boot was measured at **453.9 ms against the
jail's 61.8 ms** (+392 ms) holding **179 MB** per concurrent call. `net: outbound` alone is
declared by 42 of 56 utils and carries ~60% of all calls — about +7.8 s on a median run, which
is what the ruling excludes. Net-and-uncredentialed is 10 utils and ~1.7 calls per run: ~0.7 s,
one call's memory at a time. The Stats tab marks the selected utils beside their real call
counts and states that rate, so the budget is checkable rather than asserted.

**A credential is not always an environment variable.** `signal` and `whatsapp` declare no
`secrets:` name and keep a signed-in account in a private `fs: rw $…_SESSION_DIR`, so the
chosen counterparty is identified by a file. Both were selected by the first reading of the
criterion, which is the opposite of what the ruling asks, so the criterion excludes a declared
private PATH on the same terms as a declared secret. `fs: roots` is not such a path: it is the
run's own files, which the jail already bounds, and nearly every selected util declares it.

**What the selected set does NOT buy, measured rather than argued.** Over 145 live transcripts
and 5,065 util calls, **413 of 605 selected calls (68%) name a filesystem path in their own
arguments** — `git` 200/260, `doc` 72/72, `pytest-run` 101/104, `token-count` 5/5,
`video-extract` 10/10. An earlier reading claimed an anonymous fetch-and-parse "acts on bytes it
just downloaded rather than on the run's granted roots", which made phase 1's gap 1 (mounting
the caller's roots into the guest) mostly void. It is not:
gap 1 is the **load-bearing** gap for exactly this set, whose calls are mostly local work with
a network door rather than remote fetches, so root sharing is what an isolation path has to
solve first. Gap 2 alone is void by construction — a selected call declares no credential, so
there is nothing to inject.

**Root sharing is the engine image's own `virtiofsd`, never a host act.** It runs where the
hypervisor runs: a userspace vhost-user backend that hands `cloud-hypervisor` a unix socket and
serves paths as the container sees them, exactly as the desktop sidecar's shares do. virtio-fs
and 9p are GUEST kernel drivers, so the host needs KVM and nothing else — its module list says
nothing about either. The image installs Debian's package (trixie's, the desktop sidecar's own)
and puts it on `PATH`.

Nothing new is declared and nothing can be forgotten: the profile is read from the same
`UtilNeeds` the dispatch already resolves transitively over `calls:`, so a util that declares
nothing itself but reaches `web-request` is already net-opening, and one that reaches a
credentialed sibling is already credentialed. The second authorized profile,
`model-authored-code`, is deliberately NOT derivable from any header: it is the write_util
selftest call site (code the model wrote seconds earlier, run for the first time, no run roots
mounted), and the same source is ordinary library code a minute later.

When the VM path is unavailable the call **falls back to the jail and says so**. Refusing would
be wrong by arithmetic — the VM is an escalation above the jail, so an outage with a refusal
would take out `websearch` and `pytest-run` rather than degrade them — but a silent fallback is
worse than no selector, because the operator would believe a class of calls was isolated for
weeks. The shape is the `sandbox:` trichotomy below (strict refuses, permissive proceeds), and
the reason rides the call's OWN stderr — the run reads it in the observation — rather than a
daemon log nobody reads.

A guest that BOOTED and then failed inside says so on the same channel
(`microvm._attributed`). The fallback was announced while the working guest stayed silent, and
that asymmetry made the one failure mode this design builds in — the withheld credential
stores — unattributable from inside a run: a `git` call in a guest showed only `fatal: could
not read Username`, nothing named the guest, and the blame landed on the `git` util instead.
So a non-zero exit from a guest (never a deadline, an abort or a cancel, which isolation does
not explain) carries one line of provenance ahead of the command's own stderr, naming the
`HOME_CREDENTIALS` stores THIS call's jail listed and the guest did not share
(`microvm.withheld`) — the whole constant would be a guess about a call that asked for none.

#### The decision

`config.yaml`'s `vm_isolation: strict|permissive|off` — the same trichotomy as `sandbox:`, so one
explanation covers both. `off` is the code default, so upgrading changes no deployment's
posture; this instance runs `permissive`. `sandboxprofile.decide(profile, mode=…, unavailable=…)`
is the one place the choice is made, BEFORE launch, answering with the isolation chosen, the
profile that chose it and — when the choice is not what the profile asked for — the REASON.
`vm_available()` supplies that reason by probing every part, each of which has been absent on
this box at some point: `cloud-hypervisor`, `virtiofsd`, `/dev/kvm` and the right to open it, the
guest image, and the guest network links. An unknown setting reads as `off`: a garbled value
must never silently ENABLE an escalation. The Stats reading reports the EFFECTIVE state beside
the selected set (`isolation.effective`): the mode, whether the escalation is in force, and the
fallback phrase when it is not.

#### The launch path (`microvm.py`, `launch.py`, `guest.py`)

`utils_run.run_util` composes the call's jail exactly as always and hands the JAILED command to
`microvm.run`, which runs it through the same `run_jailed` — directly when the call is not
selected, in a guest when it is. So the guest runs `landlock.py` with the identical spec: its
kernel enforces the same ruleset, including the own-dir carve (`ownseal`), and this path never
decides a right. What it decides is what EXISTS in the guest:

| the jail spec lists | the guest gets |
|---|---|
| a root (`/usr`, `/etc`, `/opt`, the library, a granted root) | that directory at its own path, one `virtiofsd` per share, `--readonly` unless the spec says `rw`; a root nested in a share with at least its rights folds into it |
| `/proc`, `/sys`, `/dev`, `/run`, `/tmp`, `/var/tmp`, `/var/log` | the guest's OWN — no host process's environment is readable from inside |
| `~/.claude`, `~/.claude.json`, `~/.config/gh` | nothing: a selected call declares no credential, and the jail lists these only because every util shares its toolchain |
| `~/.cache`, `~/.local/share/uv`, `~/.local/state` | an OVERLAY: read through, written into guest memory, so one call cannot plant code every later call runs. Dependencies are prewarmed on the host (`prewarm_script_deps`) so the guest finds them |
| the routine's own dir, child by child | ONE writable share; the guest's Landlock carves it, and `run_jailed`'s seal check still names a changed `routine.yaml` |
| a symlink (`/bin` → `usr/bin`), a file (`~/.gitconfig`) | the link recreated; the file copied into the control share and bound over its path |

The call runs as the engine's uid inside the guest, never as the guest's root. A call needing
more than `SHARE_CEILING` (29: a 32-slot PCI bus less the host bridge, the entropy device and the
NIC) gets no guest.

**The control directory** (`~/.local/share/rsched-vm/call-*`, outside every jail's view, mode
700) carries the call: `call.json` (command, env, cwd, uid — mode 600, because a selftest's env
can hold the util's own declared secret), the mount table, the guest runner and `landlock.py`.
It is shared into the guest as `ctl` and removed when the call returns. The guest writes
`started` before the command runs, `stdout`, `stderr`, `rc`, and `done` last after a sync. The
launcher (run as a script in the call's process group, so a deadline, an abort or a cancel ends
the hypervisor and every daemon with it) relays the streams and exits with the guest's code —
or `LAUNCH_FAILED` (125) when there is no `started`: the call never began, so under `permissive`
`microvm.run` runs it in the jail and says why on its stderr. A guest that STARTED the call and
then stopped exits 1 with "do not simply run it again": a call that began is never run twice.

**The guest** (`deploy/microvm/`, built into the engine image by `build-guest.sh`) is Debian's
own cloud kernel — virtio-pci, virtiofs and FUSE built in — and an initramfs holding a static
busybox, the init and four modules (`virtio_net` and its two failover helpers, `overlay`), all
fetched through apt so the kernel is the distribution's package rather than a pinned URL that
vanishes when a mirror moves on. Everything the call executes — the interpreter, uv, the library —
is the image's own tree, shared read-only, so the guest never drifts from it.

**The network** is a tap per slot (`rsvm<i>`, a /30 each in 192.168.250.0/24), made by the
container entrypoint as ROOT (`deploy/microvm/net-setup.sh`) and owned by `mark`, so the engine's
hypervisor opens one with no privilege — the desktop sidecar's design. A launcher holds its tap
with an `flock` the kernel drops when the process ends. NAT carries the guest out; each gateway
runs a DNS forwarder (`dnsmasq` over the container's own resolver, so Docker names like `tor`
and the NAT64 override both resolve). A guest reaches what a jailed util reaches — the internet
and this host's other containers — and nothing on THIS container but DNS, and no other guest.
`passt` (an unprivileged user-mode backend) was tried first and cannot work here: it isolates
itself in a user namespace, and the host's `kernel.apparmor_restrict_unprivileged_userns=1`
refuses that to every process in the container, root included.

**Cost**, measured end to end through `run_util` on this host: ~1.4 s for a call that runs in
under 0.1 s in the jail (the boot, ~10 file daemons, a cold interpreter), ~1.3 s for a util with
a PyPI dependency once prewarmed, ~4.7 s for a shallow `git clone` over HTTPS.

## Filesystem — a per-util declaration too

The same header declares what the util needs to SEE, on the same terms as `net:`:

- `fs: roots` — the run's granted read/write roots wholesale. The right answer for a util
  that opens paths its CALLER hands it (`dir-tree ROOT`, `batch-replace MANIFEST`), and what
  every util got before this axis existed.
- `fs: none` — nothing beyond the always-mounted base (the routine's own dir, tmp, the
  toolchain caches). A util that only talks to an API needs no more.
- `fs: rw <path>` / `fs: ro <path>` — a PRIVATE store the util reaches on its own rather than
  being told about: a messenger's session directory, a state file. `$VAR` and `~` are allowed
  and resolved DAEMON-side, never from the run's environment — a run that could set the
  variable could aim the mount.

**Undeclared = none — fail closed**, and `header_problems` rejects a util without the line.
Entries combine (`fs: roots, rw $SIGNAL_SESSION_DIR`), and they resolve transitively over
`calls:` exactly as secrets and network do.

Because they resolve transitively, a `calls:` edge is also a CAPABILITY question, not only a
jail one: naming a reserved sibling hands the caller that sibling's jail terms and its
engine-injected credentials. `rsched/permissions/utilgate.py` therefore walks the tree and refuses a call
reaching a gated util the routine does not hold — see
[rules-permissions](rules-permissions.md) § The gate follows `calls:` too.

### A declaration only ever subtracts

A declared path is mounted **only when the run already holds a grant covering it**. Declaring
one asks for nothing. That is what keeps the axis safe in a system where a routine can author
its own utils: a util declaring `rw ~/.ssh` mounts nothing, because no grant covers it (and
`fsroots.never_grantable_fs` would refuse the grant anyway).

### Why a private store is subtracted from `roots`

The case the axis exists for is a credential that lives in a directory. Signal, Telegram and
WhatsApp authenticate by a LINKED SESSION on disk — the session store *is* the credential.
Before this, the only way to give `signal` its store was a routine-wide `fs_write_root`, and
the jail mounted the run's roots into **every** util it called: granting Signal its session
directory handed the Signal identity to every other util in the same run, which is a
prompt-injection away from exfiltration.

So a path some util claims as private is removed from the wholesale `roots` mount
(`sandbox.private_store_paths`, computed across the library and cached on the newest util
directory mtime). Claiming a path private is a statement about the PATH, so it binds every
util that did not claim it — compared RESOLVED on both sides, as Landlock opens it, so a
granted root that is a symlink to a store (or a store declared through one) is the store. The
grant stays exactly what it was — one explicit, auditable,
four-state decision on `fs-write:<path>` — but its blast radius is now one util instead of all
of them.

The routine's OWN directory is held apart from all of this (`SandboxPolicy.own_dir`): it is the
working directory relative paths resolve against, not a grant to be narrowed, so every util
keeps it whatever its `fs:` line says.

### `routine.yaml` is sealed at the action layer, not by the jail

"A run never writes its own config" is enforced three times on the ACTION path
(`grantpolicy`, `seals.write_gate`, `grants`) and **nowhere in the kernel**. It cannot be:
`routine.yaml` sits in the routine's own directory, that directory must be mounted
read-write, and Landlock unmasks access UP the path — a narrower rule on one file beneath an
allowed directory subtracts nothing. So a `shell` heredoc, a script, or any `fs: roots` util
handed a payload can write the file that `write_file path=routine.yaml` is refused for, and
the change takes effect at the NEXT run's boot.

What the system does instead is refuse to let that be silent: `run_jailed` reads
`routine.yaml` either side of every jailed call and, when it moved, appends a line to the
call's stderr naming it and logs a warning. Detection, not prevention — and deliberately not
a revert, because the operator's own PATCH is a legitimate concurrent writer of that file (a
Decisions-page *approve & apply* reaches a live run by design). Treat a routine holding
`shell` or `script` as able to widen its own config by one run's delay; the capability, not
the jail, is the decision.

### A shell write is an ungated write, and the record says so where an audit reads (D158/R2654)

Every write protection the engine has lives in the FILE-action gate — the `.memory/` seal, the
engine-ownership of `runs/` and `.util_outputs/`, the `routine.yaml` refusal, the
recipe-authoring boundary, `seals._removal_refusal`. A `bash -c` redirect calls none of
them, and which writes a shell line performs is undecidable in general, so nothing tries to
refuse one by inspecting the command. D158 traded prevention for ACCOUNTABILITY:
`engine/shellwrite.marks_a_write` tests the command's SHAPE (conservative in one direction
only — "may have written", never "did not") and the observation carries `ungated_write`.

**Inside the routine's own directory the KERNEL now refuses them anyway (D179).** The seals
above are path predicates — ONE table of them, `rsched/sandbox/sealtable.py`, which the file gate and
the jail both read — so `ownseal` subtracts its top-level paths from the jail: the own dir is
mounted LIST-ONLY (read-only until D207 moved the read boundary in beside it — see *The
run-history depth* below) and its UNSEALED children read-write, which means `.memory/`, `runs/`,
`.util_outputs/`, `.doc_cache/`, `routine.yaml`, the engine-written process record `LEDGER.md`
and its `.ledger/` archive (P1, `rsched/runs/ledger.py` — `cat >> LEDGER.md` was one of the three
write shapes the 2026-10 `ungated_write` records measured) and — without the recipe-authoring
permission — `main.md`/`stages/`/`tuning.yaml` are unwritable by any subprocess, however it
writes. The engine writes the ledger in-process, outside any jail. Landlock
has no deny rule (a ruleset is an allow-list of hierarchies and a nested rule can only ADD
rights), so that split mount is the only shape this can take. Two accepted costs, the
operator's own words when he decided it: a command creating a NEW top-level entry inside the
routine dir fails with a bare kernel error rather than a readable refusal, and the protection
exists only where the jail engages — under `sandbox: off`, or on a kernel without Landlock,
`ungated_write` is again the whole mechanism. Paths OUTSIDE the routine dir are unaffected: a
granted write root is a grant, and the accountability marker remains the record there.

**A call the ENGINE makes into the jail is bound by the same seal** — including when the engine
is the one that wants the output written. `read_file`'s document conversion
(`engine/files/docread.py`) caches converted Markdown under `.doc_cache/`, which is sealed, so the
util it runs may not create a name there: handing it `--out <cache path>` failed every FIRST
conversion of a document in a routine dir with a bare `[Errno 13] Permission denied` (silent
until then, because a cache HIT returns before the util is reached). There is no deny rule to
except it with, and creating the file engine-side first does not help either — the util
atomic-writes a temp file BESIDE its target, so it needs CREATE in the target's PARENT. The
shape that works is to hand the util a destination its own jail already has: a private drop
directory under `tempfile.gettempdir()`, which the toolchain mounts read-write for every util,
and then MOVE the result into the sealed store from the engine side, where the write was legal
all along. An engine-side call that wants a file written inside a sealed directory needs that
same two-step; nothing about the seal is relaxed for it.

### The run-history depth is a kernel boundary, not prompt economy (D207)

`capabilities.runs` (none | last | all) says how far back a run may read its own previous runs.
Until D207 only the ACTION layer enforced it: `read_file` refused an older
`runs/<ts>/gate.json` with *"previous runs are readable at the default 'last' depth only"*,
while `gu json get <that same absolute path>` returned it — a util is handed the path and opens
it with ordinary access, and the jail mounted the whole routine dir readable, its own `runs/`
tree included. The operator decided it is a real boundary and that it belongs where the jail is
composed.

It is enforced by MOUNTING ONLY THE PERMITTED RUN DIRECTORIES, which is the same consequence
of Landlock having no deny rule that shaped the write seal above: the routine dir is mounted
LIST-ONLY (`ACCESS_LS` — `FS_READ_DIR` alone, the new third rights class and the spec's `ls`
key), every other child of it is mounted read-only one by one, and under `runs/` only what the
depth allows plus the CURRENT run's own tree (always readable at every depth — the engine
points the model there after compaction, and a child run's workspace lives under
`runs/<ts>/sub/<n>/`). `rundepth.py` is the one predicate both enforcers compile from;
`ownseal.mount_own_dir` applies it, which covers BOTH doors into `sandbox.wrap` — the
util/script/shell path and the daemon's admission jails (`scheduling/gates/prepare.py`, which build
their own policy before a run exists and therefore fall to the closed `last` floor).

Three costs, all accepted and all consequences of the mechanism rather than choices:

* **Run ids stay enumerable.** `FS_READ_DIR` is inherited downward, so `ls runs/` and a glob
  still see every name; what is refused is CONTENT. The alternative Landlock offers is a
  routine dir that cannot be listed at all, which breaks every `ls .` and `cd` a jailed command
  makes. A glob that enumerates and then opens therefore fails LOUDLY at the open (EACCES).
* **A bare kernel error is what the command sees**, so the engine teaches instead: the call's
  observation carries `run_depth` naming the depth, the run dirs that ARE readable, how many
  were refused, and that the depth is the operator's setting to widen.
* **Only children that EXIST when the jail is composed are mounted readable.** A Landlock rule
  needs a live inode, and the own dir is no longer a single read-only hierarchy covering
  whatever appears under it — so a NEW top-level entry inside the routine dir is unreadable to
  the call that created it (it becomes readable to the next one, since every call composes its
  own jail). The write seal has carried the same cost since D179; this extends it to reads.
* **A granted root that CONTAINS the routine dir does not get carved** — `~/routines` for the
  meta routines, and the routine dir itself, which every child run holds as a root (F185). A
  root is mounted as one hierarchy, and for a routine holding that root every other routine's
  `runs/` is readable by the grant anyway, which this depth never governed. The run is TOLD
  (`run_depth.not_enforced_under`) rather than left believing in a boundary it does not have.

R2654 connected that marker to a reader. For two years its only consumer was its own test — no
read model, no endpoint, no console case — and a compensating control nothing reads is not one.
The first write-shaped command of a run now also files ONE `ungated_write` health event
(`.control/health-events.jsonl`, the machine-checked vocabulary in `health/vocab.py`), naming
the routine, the run and the turn. One row per run, not per command: a run working in a repo
makes dozens of such calls, the per-call record is already on every observation the marker
rode, and what the stream answers is WHICH RUN to open. It is not blocked work — nothing was
prevented — so it stays out of `health.vocab.BLOCKED_EVENTS`.

### The console serves a routine's granted READ roots (D172)

The two readers of a routine's files are not the same process and not in the same jail: a
routine reads inside the Landlock child jail, rebuilt per dispatch from its grants, while the
daemon that serves the console is unsandboxed and bounded by POLICY instead. That policy used to
be two directories — the run dir and the routine dir — so a run's file-activity card listed
every path it touched, rendered a clickable chip for each, and a file the run had READ from a
granted `fs_read_roots` tree answered 400. The operator's ruling (2026-10-08): *"How can the
file that is read be outside the routine's permitted paths? If the routine can access it, the
Web UI should also be able to"*.

So `GET /api/runs/{id}/file` now serves the run dir, the routine dir **and the routine's
effective read roots** — its configured `fs_read_roots` plus the instance-wide shared read-only
assets, the same expression `sandbox.policy_for_ctx` and the gate admission compile. The terms
that keep it a boundary:

- **Resolved at SERVE TIME, from `routine.yaml`, on every call.** Revoking a grant stops the
  serving at once; a verdict recorded when the file was touched would outlive its justification.
- **Read roots only.** A path under a write-only grant stays unserved.
- **A run's one-time fs grants are not included.** They live on the live `RunContext` in memory,
  so no later call could resolve them honestly.
- **Containment is still proven on the opened descriptor** (`containment.open_within`), which takes
  the same widened root list — a path test before the open can be raced by the routine's own
  util, which is the whole reason that proof exists.
- **ONE predicate decides both sides** (`web/files/servable.py`): the card renders a click only where
  the route would open the file, so a chip the console cannot honour cannot reappear. A row it
  will not serve is still listed, with the boundary named in its tooltip.
- **A row on a network share is judged OFF the request** (`web/files/card.py`, 2026-11-21).
  Resolving and statting such rows per request was the console's slowest route — up to 74 s for
  one card, 5 s for one row on the NAS sshfs share — so a background job applies the same
  predicate and the card serves the kept verdict, at most `VERDICT_MAX_AGE_S` old; until one
  exists the row reads `null` and gets no click. Local rows are still judged on every call, and
  the ROUTE still resolves everything at serve time, so a revoked grant stops serving at once.

This is an arbitrary-file read through the web tier bounded by a GRANT rather than by a
directory. It is bounded by the same grant the routine itself runs under, and the primary bearer
already authorizes everything; the routine bearer reads no wider than its own sandbox
(`tests/web/test_api.py::test_the_routine_token_reads_no_wider_than_the_sandbox`).

## Secrets — declared-only injection (every mode)

`childenv.util_env` injects from the stores ONLY the vars the util (or a `calls:`
sibling, transitively) declares on `secrets:`; every other store key is scrubbed even
when the daemon's own environment carries it. A declared name may narrow further to ONE
VERB — `secrets: DEEPL_API@credentials` (R2622, `utils/verbs.py`) — and is then injected only
while that verb runs; the verb vocabulary is the util's own `usage:` block, the running verb
is argv's first token, and a call that names no verb (a default path, `--selftest`) gets none
of the bound names. That withholding is always reported to the run
(`withheld_verb_scoped`), because from inside the util it is indistinguishable from a
credential nobody provisioned. A `calls:` edge cannot walk around a scope: the binding is
resolved over the whole call tree against the ROOT call's verb. `STRIP_VARS` (the LLM billing keys, and the
SSH-agent vars `SSH_AUTH_SOCK` / `SSH_AGENT_PID` — so a forwarded agent can't route around
the per-routine machine binding) never pass, declared or not. The engine also injects a few
per-run secrets through this SAME gate — the routine's OWN scoped secrets (D103), its OAuth
connection tokens (`<PROVIDER>_ACCESS_TOKEN`), its bound remote machines
(`RSCHED_MACHINES` / `RSCHED_MACHINE_KEYS`) and its inference endpoints (`RSCHED_LLM` /
`RSCHED_LLM_KEYS`, F868 — endpoint metadata plus the role map, and the api keys for the
endpoints this routine's own roles resolve to) — each reaching a util only if the util declares
the var. The endpoint vars are not the thing `STRIP_VARS` forbids, and the difference is
INHERITANCE: a stripped name is a provider's well-known one (`ANTHROPIC_API_KEY`,
`OPENAI_API_KEY`) carrying whatever account the daemon happened to hold, invisible in the
util's header; these are named for this engine, must be declared to arrive, and carry the
endpoint the routine is configured to run on — so a util billing through them bills its own
routine's account, which is what the strip list protects and could not express. This layer needs no kernel support and applies even with `sandbox: off`. WHICH
CENTRAL store secrets a routine's calls may receive at all is the user's per-routine decision
(the four-state grant rows `secret:<NAME>` in routine.yaml `grants:` — an undecided REQUIRED
name files a blocking access request on first use; docs/rules-permissions.md). A request for a
RESERVED UTIL carries those rows with it (F562): an access request for `util:<name>` also names
`secret:<NAME>` for each secret that util declares, so one decision makes the granted util
usable instead of the call running straight into a second blocking request — verb-bounded, so a
`NAME@verb` secret rides only with a grant reaching that verb (`engine/asks/exposure.py`). A
ROUTINE-SCOPED secret (`secrets.d/<slug>.env`, the *Own secrets* section on the routine page
or in a conversation's capabilities panel) has
no such decision: it is the routine's own, implicitly exposed to its runs and to no other
routine, and it SHADOWS a central value of the same name — so those engine extras winning
the merge is the shadowing rule, not an accident. It stays under the declared-only gate like
everything else. An **OPTIONAL** secret
(declared `NAME?`, D51/F290 — it backs a feature most calls don't use, like page-fetch's
Basic auth) never files that request: not granted → it is WITHHELD from the child env and
the util or script observation says so, so a public call runs prompt-free and an auth-needing
one requests exposure explicitly (`ask_user` with `request: "secret:NAME"`). A **DECLINED**
REQUIRED name is withheld the same way and the call RUNS without it (F756): a decline protects
the CREDENTIAL, not the util, and the observation says how many were withheld because the user
declined them (a count, never the names — R17). A util that truly cannot work without it fails
INSIDE, visibly, with its own message, which is already what a declared-but-unset secret does.
Forbidding a util is a `util:` grant or a reservation; a secret row is not that lever, and
reading it as one refused `gu mail --account default` for a declined FAU credential it never
touches (the measured specimen). The exposure ask's own `default` says so too, so the question
no longer offers a decline the engine cannot keep. The two util
calls the ENGINE makes on a run's behalf file no exposure ask (the run chose neither the util
nor its arguments). `view_image`'s vision fallback (`mediaops.vision_describe`) is made in the
run's environment all the same: the routine's own scoped key shadows the central one, a
not-granted optional secret is withheld, and a secret the user DECLINED for the routine is never
handed over — the fallback is REFUSED instead, where a util the run called is withheld from and
proceeds. That asymmetry is the operator's recorded answer to **D213** (2026-10-25): *the engine
refuses for calls IT chose to make and withholds for calls the RUN chose.* One rule read from
the run's side — a decline never silently degrades work the run did not ask for: a call the run
wrote comes back degraded and judgeable, a call the engine made for it comes back refused with
the reason, instead of failing inside a util the run never invoked. `read_file`'s document conversion
(`docread.converted`) needs no credential at all, so it withholds every secret its util's tree
declares, and runs offline (above). Optionality has ONE
precedence: a `?` on the util the run CALLED wins over a required declaration in a util it
`calls:`, because only the called util knows whether the path reaching that sibling is taken
(a scorer requires its own key; a util that scores only under one flag marks the key optional
and runs prompt-free without it). Between two siblings the strict rule stands — one required
declaration makes the name required. The same rule applies to a per-routine script's
`calls:` tree. Blast radius after both layers: a prompt-injected util can leak at most its
own declared secrets, not the store.

A secret a call was HANDED does not come back through its output either. The capture seam
every util and script passes (`process.run_jailed` → `captured_output.read_capped`) is
given the injected name → value pairs (`childenv.injected_secrets`; a script's are its
`env_secrets`) and replaces each value of at least `REDACT_MIN_CHARS` (8) by
`[secret NAME redacted]` in both streams — before the observation, the transcript, the
`.util_outputs/` spill and full-text search each make their copy. A util that echoes its
request headers, or a script that dumps its env on a crash, used to write the token verbatim
into every one of them. The cut of an over-long capture never splits a value, so no prefix
survives in the preview. It is a backstop for the accidental print, not a boundary: a util
that transforms the value before printing it (base64, a substring) is not caught, which is
why declared-only injection above is the layer that limits exposure. `shell` is handed no
store secret, so its OUTPUT has nothing to redact.

A credential inside the COMMAND, not its output, is screened separately (D317,
`redaction/commandscreen.py`). The output seam screens what a command PRINTS; what the command WAS
used to be stored verbatim — a shell observation's `command`, the `assistant_action` event that
records the same action, the `ungated_write` health row — so HTTP basic auth inline
(`curl -u user:pass`), URL userinfo and `--password=` survived in retained run records beside
the output they had already been removed from. Screening the command needs a secret set the
handed one cannot supply (`shell` is handed nothing), so the set is the instance's OWN needle
set, `needles.collect`: the daemon-side credential VALUES, held in the engine process for
the length of a run, matched but never rendered — only the NAME reaches a record, in the same
`[secret NAME redacted]` vocabulary (`marker.redaction`) and above the same
8-character floor. WHAT RUNS IS NEVER SCREENED: the command executes as the run wrote it and
only the recorded copy is substituted, so a redacted record is not replayable as a command.
TWO LIMITS, both deliberate: only a credential this instance STORES is a needle, so one typed
into a command line that the instance does not hold (a one-off password, a colleague's token,
a value a command computes) stays verbatim; and the screen is on the way IN, so records
written before it keep what they already hold.

A credential a routine WRITES into its own tree — a copy of the server config, a key quoted in a
note — is readable to every routine that holds `~/routines`; the library mirror would carry
it off the machine. The jail cannot see what a `shell` command or a script writes, so that guard
sits where the tree leaves the box: library-sync's export withholds files carrying a credential
the instance holds and reports each to the routine that keeps it (docs/architecture.md,
Libraries & seeds). "Every" is what that guard AIMS at, not what it could promise on its own:
the export runs inside the jail, which hides the very stores it must match against, so its own
`withheld_coverage` reads `partial` and an empty `withheld` list can mean "nothing was compared"
rather than "nothing is there". Since D296 the comparison is available where the values are —
`GET /api/credential-screen` screens a named path inside the instance's homes and answers with
names, coverage and the digest of the bytes it read, so a caller can tell a screened file from
an unscreened one. It remains a defined-policy screen, not a universal detector: a credential
the instance does not store, one under 8 characters, or one transformed before it was written
is outside what any by-value match can see.

Three NON-secret vars ride along for every util and script: `PATH` (the library root, so
`gu <sibling>` resolves), `GLOBAL_UTILS_HOME`, and `RSCHED_UTIL_TIMEOUT_S` — the deadline
this call was given. A util that waits on something slow sets its own timeout inside that
budget and reports what it captured; one that lets the budget expire is terminated with its
process group — SIGTERM, then SIGKILL 30 s later for whatever ignores it — and keeps only what
it had printed, exit 124. A call whose run is aborted is ended the same way at once and exits
130, with the note saying so (docs/authoring.md § the util env).

**Never run `uv` in the container as root.** `docker exec` defaults to root, and uv creates a
per-script environment under `~/.cache/uv` at every util call — so one root-run `uv` leaves
`environments-v2/` root-owned inside a tree the uid-1000 daemon must write, and EVERY util call
in the instance then dies with `Permission denied` (observed 2026-08-26). Use
`docker exec -u 1000:1000`. The entrypoint repairs the ownership on start, so a restart heals it.

## The mode — config.yaml `sandbox:`

- `permissive` (**default**) — jail whenever the kernel supports Landlock; warn once in
  the daemon log and run unsandboxed when it doesn't. A capable host is protected, an
  incapable one keeps working.
- `strict` — refuse to run utils unsandboxed: the util call returns an error observation
  naming the fix. Same for a `net: none` util on a fs-only (ABI < 4) kernel.
- `off` — never wrap. Secrets scoping still applies. Quoted or bare: YAML reads a bare `off`
  as the boolean false, and the loader takes that as the word, for this key and for
  `vm_isolation:`.

Set it in **Settings → Server** (takes effect on the next util call) or in `config.yaml` directly.

Verified 2026-07-17 on the production deployment: Landlock ABI 4 (filesystem + TCP) is
fully functional **inside the rsched Docker container** under Docker's default seccomp
profile (kernel 6.8) — no compose changes needed.

## Never recreate a user-deleted util

A related trust rule with the same shape (the user's deliberate act outranks a run's
convenience): `write_util` for a slug whose `utils/<name>/main.py` has a **deletion in
the library's git history** is rejected inside the schema-retry cycle (never costs a
turn). The correction routes to a blocking ACCESS REQUEST for the entity
`recreate:<slug>` (docs/rules-permissions.md); an allow-now decision in the same run
unblocks the recreate (`authoring.recreate_denial`, probe: `utils/library.py` `was_deleted`) —
deliberately with no allow-forever, so a fresh deletion always outranks an old grant. Any prior deletion counts — the web UI is the only deliberate
delete path, so every deletion is user intent. The boot seed-sync obeys the same rule:
a user-deleted seed util is never resurrected (`seed_sync.sync_seed_utils`).
