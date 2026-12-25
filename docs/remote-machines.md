# Remote machines

A **machine** lets a routine run commands and move files on a remote host over SSH — for work
that needs specific hardware the daemon box doesn't have (a GPU for training/inference, a big
build server). The operator registers a host once in the web UI; a routine BINDS it by name; the
run acts on it through the `remote` util, never touching credentials directly.

Machines are a **resource binding**, like `models:`, `connections:`, and `fs_roots` — not a
capability. The `config.yaml` `machines:` catalog is operator-only; the routine.yaml `machines:`
list *is* the grant. No run creates or changes either (routine.yaml stays sealed). A key only ever
reaches a util the routine explicitly binds.

## The split that makes it work

Like OAuth connections, the two halves live in different places because a run is headless and
sandboxed:

- **Enrollment — the daemon/web process.** Adding a machine, scanning its host key, and testing
  reachability happen in Settings → Machines. The host-key SCAN and the TEST run the real `remote`
  util server-side, so what Settings proves is exactly what a run gets.
- **Use — the run.** A run only READS the bound machines' connection details + private keys, which
  the engine injects as env vars (below). A run never edits the catalog.

## Where the pieces live

- **`config/machines.py` `MachineConfig` + `config/server.py` `ServerConfig.machines`** — the catalog, one entry per host:
  `host`, `user`, `port` (default 22), `key_var`, `host_key`, `share`, `workdir`, `description`,
  `tags`, `exclusive` ([below](#exclusive-compute-one-job-at-a-time-in-turns) — set in
  `config.yaml`; the Settings form has no control for it, and a save there keeps every field it
  did not send). Instance-wide config in `config.yaml`. **No secret lives here**: `key_var` names
  a Secrets-store key holding the private key (PEM); `host_key` is the server's PUBLIC host key.
- **The Secrets store** holds the actual private key under the `key_var` name (e.g.
  `GPUBOX_SSH_KEY`). The setup wizard generates it there itself (`<NAME>_SSH_KEY`); set by hand on
  Settings → Secrets, it must be an UNENCRYPTED key of a supported type (ed25519 / ecdsa / rsa).
- **`machines/bindings.py`** — `machines_for_routine(names, catalog)` resolves a routine's bindings +
  the Secrets store into the two env vars the `remote` util receives:
  - `RSCHED_MACHINES` — non-secret connection metadata (host/user/port/host_key/workdir/…).
  - `RSCHED_MACHINE_KEYS` — `{name: private-key PEM}` (a credential; its name ends in `KEYS`, so
    the util-authoring gate forces its declaration).
  Both obey the SAME declared-var rule store secrets obey (`childenv.util_env`): a value reaches
  a util iff the routine binds the machine AND the util declares the var. A run may request an
  unbound catalog machine (`ask_user` with `request: "machine:<name>"`,
  docs/rules-permissions.md): allow-forever adds the binding; allow-now covers EXEC for the
  asking run only — the sshfs share is mounted at binding time by the daemon, so mounts come
  with forever-bindings.
- **The `remote` util** (`util-seed/utils/remote`) — the ONLY thing that opens an SSH
  connection. Host keys are PINNED (a mismatch, or an unscanned machine, refuses to connect).
- **`web/settings/machines.py`** — the Settings CRUD + `scan-host` + `test`; the setup wizard's
  `key` / `install-command` / `install` are `web/settings/machine_access.py`. The routine page's
  Machines card binds catalog machines to the routine (`routines/patch` PATCH `machines`).
  Conversations bind identically (D102): the conversation header mounts the same card
  (`web/conversations/config.py` PATCH `machines`), and a running reply can ask in-flow with a
  `machine:<name>` access request — one click injects `RSCHED_MACHINES` from the next turn.

## Setting one up: the wizard

**Settings → Machines → + set up a machine** opens a dialog that shows ONE short step at a time
(*Step n of 4*, back / next); the daemon does every step it can, and nothing is copied by hand
but, at most, one line:

1. **Machine.** The host (the name routines bind follows it until you type one) and the SSH
   port. *Next* scans the box's host key and pins it.
2. **Login account.** A new **restricted** user (recommended — the hardened setup below) or an
   **account that already exists**, which warns that a run acts with its full rights: an admin
   (sudo, or the docker group) can change anything on the box, including the scheduler itself
   when it runs there. *Next* saves the machine (workdir: that user's home).
3. **Install the key.** The daemon generates an ed25519 login key straight into Secrets as
   `<NAME>_SSH_KEY`, the machine's `key_var` (a `key_var` already holding a readable key is
   REUSED — another machine may share that secret; the wizard never rotates a key). Then:
   - **by password** (the default) — restricted user: an admin account and its password; the
     daemon logs in as that admin and runs `deploy/setup-remote-agent-user.sh` under `sudo -S`,
     with the admin as co-owner. Existing account: that account's own password; the key is
     appended to its `~/.ssh/authorized_keys`. The login uses the system `ssh` with the PINNED
     host key checked strictly (a mismatch sends no password) and the password reaching ssh only
     through an askpass helper's environment — never argv, disk or a log
     (`machines/access.py`, `run_with_password`). It is used for that one login and kept nowhere. A box that allows
     key login only refuses it.
   - **or one pasted line** — *I'd rather paste a command*: the same install as a single
     command, run on the box as the named account (restricted user: an admin; sudo asks at the
     terminal). The setup script travels base64 inside the line, so the box needs nothing but
     bash and sudo. After *copy command* the dialog re-tests every few seconds for three
     minutes, while it stays open.
4. **Done.** The ordinary *test* has passed — the exact pinned, keyed path a run connects by.
   Bind the machine on a routine's page: *Limits & reach* → *more* → *Machines* → tick it →
   *accept changes*. The binding is the whole grant: the `remote` util acts on bound machines
   only.

The description, share and **exclusive** are not wizard questions: set them afterwards with the
row's **edit**. Every installed key carries `no-agent-forwarding,no-X11-forwarding,no-port-forwarding` — a run
needs exec and SFTP, never forwarding. An existing row's **set up access** opens the same wizard
at step 3 (to put a machine's key back on a reinstalled box, say), with a link to switch between
"the user exists" and "create it as a restricted user". **add or edit by hand** is the
raw form over every catalog field — `key_var` naming a secret you set yourself on Settings →
Secrets (an UNENCRYPTED ed25519 / ecdsa / rsa key), *scan host key*, and `exclusive` among them.
The routes are `web/settings/machine_access.py` (`key`, `install-command`, `install`) beside the
catalog's own in `web/settings/machines.py`; the key and the two install lines are built in
`machines/access.py`.

## Creating the restricted remote user

`deploy/setup-remote-agent-user.sh` (run as root **on the remote host**) creates a locked-down
login the util can use for anything — including GPU work — without handing it the keys to the box:

- A user (`agent` by default) with **no sudo**, a **locked password**, and **key-only** login.
- Its **own** standalone home (`/home/agent`, mode `2770`, setgid) — never nested inside an admin's
  home, so nothing of the admin's is exposed. Pass `AGENT_COOWNER=<admin>` to add that admin to the
  agent's group, keeping them full read/write access to everything the agent produces.
- The pubkey stored **root-owned** at `/etc/ssh/authorized_keys/<user>`, scoped by a
  `Match User <user>` sshd block (which also turns off password auth, X11 and agent forwarding for
  it). Root ownership is what keeps a group-writable home valid under sshd `StrictModes`, and means
  the agent can't append keys to escalate its own persistence. The script validates with `sshd -t`
  before reloading and restores its backup on failure.
- Membership in `video`/`render` for GPU access. NVIDIA device nodes are typically `0666`, so
  CUDA / PyTorch / TensorFlow need no further grant; the account runs the full toolchain as an
  ordinary unprivileged user. This is least-privilege via ownership/groups, deliberately **not** a
  chroot — a chroot would make a working CUDA stack impractical.

The wizard runs it for you (step 3 above). By hand:

```bash
# on the remote host, with the util's PUBLIC key in agent.pub beside the script:
AGENT_COOWNER=<admin-user> sudo -E bash deploy/setup-remote-agent-user.sh
```

then store the matching **private** key on Settings → Secrets, and set the machine's `user`,
`key_var`, and `workdir` (= the agent's home) in *add or edit by hand*. Re-running the script
with another key APPENDS it: two catalog machines may log in as the same user, each with its own
key.
The pinned **host key is per-host**, so switching the login user from an admin account to the
restricted one needs no host-key re-scan.

## Using it (in a routine)

The model sees its bound machines in the prompt's CAPABILITIES section and acts through the
`remote` util:

```
remote list                                     # the machines this routine can reach
remote exec gpu-box --command "nvidia-smi"      # run and WAIT (short commands only)
remote submit gpu-box --command "python train.py"   # DETACHED job → a job id
remote status gpu-box --job <id>                # done (+ exit) | running | queued | stopped | pending | nojob
remote logs   gpu-box --job <id>                # stdout + stderr so far
remote cancel gpu-box --job <id>                # terminate the job's process group
remote queue  gpu-box                           # who is waiting, in the order they will run
remote push gpu-box --src ./data.tar --dest /srv/data.tar   # SFTP upload
remote pull gpu-box --src /srv/out.ckpt --dest ./out.ckpt   # SFTP download
remote pubkey gpu-box                           # the PUBLIC key a run presents, to install
```

**A box that stopped accepting the key** (a reinstall, a restored snapshot, a home directory
replaced by an upgrade) needs the key put back, and the private half lives in the Secrets store.
`pubkey` derives the public half with the same loader `connect` authenticates with and prints
the `authorized_keys` line, its SHA256 fingerprint and where it goes: a box set up with
`deploy/setup-remote-agent-user.sh` reads that user's keys ONLY from the root-owned
`/etc/ssh/authorized_keys/<user>`, so a line appended to `~<user>/.ssh/authorized_keys` there is
never read.

**Long jobs.** `exec` has a timeout and loses output if the connection drops — it is for short
commands. A multi-minute-to-hours GPU job belongs in `submit`: it starts a detached process (its
own session/process group, survivable, killable via `cancel`) and returns a job id. Then either
poll `status`/`logs`, or pass `submit … --notify-webhook <the routine's own trigger URL>` so the
remote job POSTs the routine on completion — the routine fires to collect the result, and no run
sits polling for hours. (See [triggers](triggers.md) for the routine's webhook URL.) `status` says
`queued`, never `running`, for a job still waiting its turn on an exclusive machine, and a
`stopped` job's `ran` says whether its command had started.

**Three things about the shipped command line, each of which cost a run to learn:**

- **`~/.local/bin` is on PATH, because nothing else would put it there.** A non-interactive SSH
  shell sources no profile, so `uv` — and with it `gu` — was simply absent from every command
  and every detached `job.sh`, while the same tool worked in the operator's login shell. Every
  line this util ships now starts by prepending the remote user's own `~/.local/bin`.
- **`--cwd` ships `cd DIR || exit 1;`, never `cd DIR && CMD`.** With `&&` the shipped line is
  one and-list, so a trailing `&` backgrounds the WHOLE list — and the surviving subshell still
  holds this SSH session's stdout and stderr, which means the session cannot finish even though
  the command itself is gone. The exec read now polls the exit status instead of reading to EOF,
  so a command that leaves the pipes open is reported on stderr rather than hanging the call.
  Detach properly inside the command (`nohup CMD > log 2>&1 < /dev/null &`) or use `submit`.
  A DIR starting with `~/` is the remote user's home, on `exec` and `submit` alike: it ships as
  `"$HOME"/…`, because quoting the whole path kept the tilde literal and every such call failed
  with "No such file or directory" before CMD ran.
- **`exec --timeout` defaults from the action's own `timeout_s`** (less a margin), so the util
  REPORTS the timeout — `timed_out: true`, exit -1, and the output captured up to that point —
  instead of being killed by the engine with nothing to show. Two equal clocks raced and the
  engine won every time. A timeout does not prove the remote command stopped — and `exec` keeps
  no durable log: inspect the box before retrying, and use `submit` for anything long.

## Exclusive compute: one job at a time, in turns

A GPU is a single resource. Two training jobs on one card do not run half as fast; they run out
of VRAM. Set a machine's **`exclusive: true`** (the *exclusive* box on its Settings → Machines
form) and `remote submit` stops launching straight away: it takes a QUEUE TICKET, and the box runs
the jobs one at a time.

The order is **fair share** — round-robin across ROUTINES by each routine's oldest waiting ticket,
FIFO within one routine. Three jobs from `funscript-trainer` and one from `voice-model-trainer`
run `f1, v1, f2, f3`: the routine that asked once does not wait behind the routine that asked
three times. That ordering is defined ONCE, as the `remote` util's `fair_share_order`, and the
util ships it to the box inside the queue script; the box orders over the whole round — the
turns already spent as well as the ones still waiting — and the scheduler only reads the order
back, never re-derives it, so the position a run is told is the order the machine will actually
use.

Three properties are load-bearing:

- **Nobody blocks.** `submit` returns a job id and a queue position immediately. The run reads its
  place in CAPABILITIES and spends itself on work that does not need the machine.
- **Every ticket carries a deadline.** A detached job has no live process to heartbeat against, so
  a wall clock is the only thing that makes the queue self-healing. Past it the job is killed and
  its ticket dropped.
- **The truth is ON THE BOX.** The tickets are files under the machine's own job root, so the
  queue survives a daemon restart, a container recreate and an instance migration, and the `remote`
  util enforces it at the one place that opens an SSH connection. The daemon mirrors it into
  `<routines>/.control/machine-queue/<name>.json` **at most once a minute** so the prompt and the
  console read it without an SSH round-trip; a machine that cannot be read says **UNKNOWN**, never
  *free* — an unreachable box reading as free is the one failure mode that would cause the very
  collision this prevents. The refresh rate follows what a reader tolerates (a mirror is shown as
  truth for 15 minutes), not the 5s tick that notices it is due: every read is an SSH session and
  an interpreter boot on the box, and only one refresh runs at a time, so an unreachable machine
  costs one attempt a minute instead of one per tick.

Like every other machine guard, it is COOPERATIVE. A human working on the box, or a `shell`
action, still bypasses it. The remote host is not sandboxed and the queue does not change that.

*Why not a lock.* A mutex answers "may I go now?" with yes or no, and on a daily cron "no" is what
two of three routines get every day, with nothing recording that they asked. A bare `flock` blocks
instead of refusing, but in arbitrary order, and one routine's three jobs starve another's one.
Before this existed, three routines sharing `predator` had each invented their own lease protocol
in their own `scripts/` and shared-store files — incompatible, invisible to the daemon, and one of
them once had to reclaim an 18-hour-stale lease by hand.

## Root command check: a run holding a root login has its calls risk-rated

A machine whose login is root — or can become it — makes what a run sends there work done as
root. So while a run (a routine's or a conversation's) holds such a machine, bound or granted
mid-run, its routine's **root command check** decides what the decision model rates before it
runs (`root_check` in routine.yaml; the routine page's *Limits & reach → Root command check*,
the conversation header's capabilities panel):

| mode | what is rated |
|---|---|
| `remote` (the default) | the `remote` util's `exec`, `submit`, `push` and `pull` to a root machine, with the **five commands this run last sent to that machine** |
| `any` | every tool call the run makes — all but `finish`, `ask_user`, `report`, `wait`, `children`, `do_nothing`, `goal` and `kill` — with the **five calls it made before** |
| `off` | nothing |

The routine's `decision` role (else the instance `decision_model`, docs/decision-models.md)
answers one yes/no question. **Under P(risky) 0.5 the call runs** with nothing added to its
observation. **At or over it — or with no verdict at all** (no decision model, the model
unreachable or refusing) — a top-level run or conversation files a blocking **root command**
approval (`command-approval`) naming the call, the five before it and the verdict, and waits.
Its options are *approve*, *decline*, and — for each OTHER mode — *approve, then check … for
this run* or *… from now on*. A switch approves the call and changes the mode: for this run
the engine applies it (read back from the transcript, so a resumed leg keeps it); "from now
on" is also written into routine.yaml by the web at click time, like an access request's
forever-decision (`web/questions/config_writes.py`). *decline*, or the ask timing out, leaves the call
unrun and the run reads `OBSERVATION (<kind> NOT run): root command check (…): …`. A child or
detached run cannot ask, so its flagged call is refused outright. A mid-run edit of the
setting on the routine page is adopted at the next turn and replaces a switch made earlier.

- **Who counts as root is asked of the box, never guessed from the user name.** The Settings
  **test** (and the wizard's last step) runs `id -u; id -Gn` through the `remote` util and
  records the answer under `<routines>/.control/machine-privilege/<name>.json`, keyed to the
  host, user and port it was probed as: uid 0, or membership in `sudo`, `admin`, `wheel`,
  `docker`, `lxd` or `root`, is root. A machine **never probed counts as root**, and a changed
  user, host or port makes the old answer someone else's; a run probes each never-probed machine
  it holds once, at start or before its first checked call. Settings → Machines shows each
  row's answer, and the machine lists on routine and conversation pages mark root logins
  **root**. The restricted `agent` user the wizard creates probes as unprivileged.
- **The key follows the check.** While the check is not `off`, a root machine's private key
  reaches only a DIRECT `remote` util call (`engine/actions/exec_env._machine_env`); a script, or another
  util whose `calls:` names `remote`, receives the machine's metadata but not its key, since the
  commands it would send are ones the check never sees.

The pieces: `rsched/permissions/rootmodes.py` (the modes and the warning's options), `rsched/machines/privilege.py`
(the probe, the record, `is_root`), `engine/asks/rootcheck.py` (the gate, called by
`route.dispatch_checked` for every action the run takes — a `background: true` call on
its starting turn — while an operator's slash command goes unchecked). Settings patterns do not
govern `root_check`: like action chaining it is the operator's own switch. Like the queue it
guards what runs send: a person on the box is not checked, and a `share` mounted from a root
machine is written as root by ordinary file actions in `remote` mode — mount shares from an
unprivileged login, or use `any`.

## Filesystem: mounting a share

Set a machine's **`share`** (a remote directory) and, whenever a routine binds that machine, the
engine mounts it over sshfs at **`<routine>/mnt/<machine>/`** for the run's lifetime. Then
**ordinary filesystem utils (and `read_file`/`write_file`/`edit_file`) work on remote files with
no transfer step** — `push`/`pull` become unnecessary for anything under the share.

This is the clean division: **compute crosses via `remote exec`, the filesystem via the mount.**
The mount virtualizes *files*, not *compute* — a util reading a mounted file runs on the daemon,
not the GPU, so the actual GPU work still goes through `remote exec`; the mount just makes staging
inputs and collecting outputs seamless around it.

How it works, and why it is safe:

- The **engine** (not a sandboxed util) does the mount, like OAuth consent — so the private key
  never enters a util. The key + a pinned-host-key `known_hosts` are written to a daemon-private
  dir the util sandbox keeps invisible, and removed on unmount.
- The routine dir is already a sandbox **write root**, and a Landlock rule on it covers the sshfs
  sub-mount (verified) — so a util reads/writes the mounted files under the exact same jail as any
  local file, with no extra grant. Reaching the *filesystem* of a machine needs only the binding +
  a `share`.
- `mnt/` is gitignored, so the engine's autocommit never pulls the remote filesystem into the
  routine's repo.
- Mounting is **best-effort**: an unreachable host, a missing key, or no `sshfs` on the host logs a
  warning and the run proceeds without the mount. It is unmounted on every exit path; a crash
  leaves a stale mount that the next run clears before remounting.
- **A live share makes the routine's directory expensive to WALK, for every other run too.** The
  mount sits inside `~/routines`, so anything that walks that tree crosses it and pays a network
  round trip per entry — and a remote that has stopped answering turns the walk into a hang. On
  2026-09-23 three whole-tree scans by an unrelated routine were killed at their deadlines with
  no output (306s, 241s, 180s) while every other call in the same run answered in a second; the
  same scans take under a second with no such mount present. Nothing can cheaply tell a stale
  share from a local directory from inside a util: `/proc/self/mountinfo` is not readable in the
  Landlock jail, and by `st_dev` alone every data home is already its own device while a live
  sshfs share looks like the image layer, so a `find -xdev` prune both over- and under-shoots
  (built and reverted, with the measurement kept in `code-search`'s `walk_files`). What holds is
  the DEADLINE the engine already hands every util in `RSCHED_UTIL_TIMEOUT_S`: a walker that
  honours it returns what it reached and names where it stopped, instead of being killed holding
  the answer. A tree-walking util that ignores that variable has this failure mode.
- **A mount is PROVEN before it is advertised** (R514). `sshfs` daemonizes, so a zero exit means
  the helper forked, not that the share is readable — and because the mountpoint directory is
  created *before* the mount, a failure used to leave an empty directory standing exactly where a
  populated share was promised. That is indistinguishable from an empty share: a run listed
  `mnt/<machine>/…`, got nothing back, and could reasonably conclude its source was gone (or write
  files that never left the daemon). So the engine now polls the mountpoint until it is a real
  mount whose root actually reads (a stale FUSE endpoint raises `ENOTCONN` there and counts as
  dead, never as empty). A share that does not come up within that window:
  - has its **mountpoint directory removed**, so `mnt/<machine>/` does not exist at all — a read
    fails on a missing path and a write cannot silently land on local disk. Only an *empty*
    directory is ever removed; clearing a lookalike must never become deleting data.
  - is named to the RUN, with its reason, in the CAPABILITIES block: the machine's row reads
    `SHARE NOT MOUNTED this run (…)` instead of the mount line. The row reports what the run
    actually has, never what the catalog asked for — a share is advertised only once proven live.
    Child runs inherit that state along with the fs roots that reach the mounts.

**Deployment note (Docker):** FUSE inside the container needs the fuse device + `CAP_SYS_ADMIN` +
AppArmor unconfined, and the `sshfs` package. The shipped `Dockerfile` installs `sshfs` and
`docker-compose.yml` grants the three — inert unless a bound machine sets a `share`. On a bare-host
install, just `apt install sshfs` (or your distro's equivalent).

**Performance:** sshfs is a network round-trip per I/O — ideal for stage → compute → collect, but
for heavy random I/O (or mmap / file locking) `pull` the file, work locally, then `push` it back.

## Security

- **Host keys are pinned.** Each catalog entry stores the server's public host key; the run
  verifies it strictly (paramiko `RejectPolicy` — no trust-on-first-use in a headless run). A
  mismatch (the host's key changed, or a MITM) refuses to connect with a clear message; re-scan in
  Settings if the change was legitimate.
- **Keys come from the Secrets store, not `~/.ssh`.** The util sandbox keeps `~/.ssh` invisible
  exactly as before (see [sandboxing](sandboxing.md)); a machine's key is injected only into the
  `remote` util, only for a bound machine. `SSH_AUTH_SOCK` / `SSH_AGENT_PID` are scrubbed from
  every util, so a forwarded agent can never route around the binding.
- **The remote host is NOT sandboxed.** A command there runs with the login account's full
  privileges. Use a dedicated, least-privilege remote user; the sandbox protects the daemon host,
  not the target.
  A run holding a root login has its calls risk-rated first
  ([above](#root-command-check-a-run-holding-a-root-login-has-its-calls-risk-rated)).
- Private keys never enter the prompt, transcripts, or the search index (the config dir and tool
  observations are excluded); only the non-secret catalog metadata is ever shown.

## Limits (today)

- **One key per machine** (the `key_var` secret). Key rotation is a Secrets edit.
- **Unencrypted keys only** — a headless run has no passphrase channel.
- Host-key scanning offers ed25519 / ecdsa / rsa; paste an `ssh-keyscan` line by hand for anything
  else.
- No connection multiplexing — each `remote` call opens and closes its own SSH connection.
