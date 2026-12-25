# Running rsched in Docker + migrating to another host

The container is the **engine environment only** — Python + `uv` + `git` + Node 24 LTS + the
`claude` CLI, every base image pinned by digest ([The image](#the-image)).
Everything mutable is **bind-mounted**, so the whole system moves as a tarball of those directories
and the container itself stays disposable. Every data home is a bind for that reason: one that
isn't dies in the container's writable layer on the next recreate.

Compose defines three **sidecar services**, for the same reason each time: the engine image stays
engine-only and the daemon supervises no second process. `docker compose build` builds every image
(the engine, `tor`, `chrome`, and `desktop` on a host that runs it); compose pulls none.

- **`tor`** (`deploy/Dockerfile.tor`) — the SOCKS proxy the `darknet` util egresses through,
  reachable only from the compose network. Its state is the one named volume (`tor-data`,
  regenerable guard state, so it is deliberately not part of the tarball). See `docs/darknet.md`.
- **`chrome`** (`deploy/Dockerfile.chrome`) — a headful Chrome on a virtual display holding
  LOGGED-IN site sessions, which every `--cdp` util drives. It sits on its OWN network at a
  fixed address — CDP is `http://172.30.7.10:9222` — rather than in the engine's namespace,
  which the engine's drain-and-exit restarts would strand. Both its ports are behind a
  bearer-token proxy (`BROWSER_CDP_TOKEN`, step 1). Unlike tor it carries real state:
  `${RSCHED_HOME}/chrome-profile` is a **bind mount and part of the tarball** — lose it and every
  site is signed out. A person signs in over noVNC, published on the host's loopback only. See
  `docs/browser-sessions.md`.
- **`desktop`** (`deploy/Dockerfile.desktop`, behind the `desktop` profile) — the agent
  desktops: one Cloud Hypervisor microVM per routine running XFCE, booted on demand and
  stopped when idle, which the `desktop` util drives. It needs `/dev/kvm` on the host. Two
  tokens, never equal: `DESKTOP_VM_TOKEN` (the routines', in front of the broker) and
  `DESKTOP_OPERATOR_TOKEN` (the console's, in front of every screen). Its disks under
  `${RSCHED_HOME}/desktop-vm` are deliberately NOT carried — see
  [The agent desktops](#the-agent-desktops) and `docs/desktop-sessions.md`.

**No model transport runs here.** Every model call leaves through a separate gateway stack,
[llm-interfaces](https://github.com/wehnsdaefflae/llm-interfaces) — Otari on the docker host's
`:4000`, with the CLIProxyAPI that holds the subscription logins beside it on `:8318` — which the
engine reaches on the bridge address `172.17.0.1`. Its state, logins included, is that stack's to
carry and back up. Until 0.483.0 this file ran its own CLIProxyAPI as the `cliproxy` service
behind a `claude-proxy` profile; see [model gateway setup](../docs/model-gateway.md).

Container paths are always `/home/mark/...` (routines and config bake absolute paths, so they must
not change). Host paths are `${RSCHED_HOME}`-relative (default `/home/mark`).

---

## 1. On this machine — build + verify

The compose file refuses every command until `BROWSER_CDP_TOKEN` is set: it is the one
credential in front of the browser's CDP and noVNC ports, which authenticate nothing of their
own. Keep it in `.env` beside `docker-compose.yml` (gitignored, and carried by the migration
bundle with the checkout), and put the SAME value in **Settings → Secrets** under the same name
once the console is up — the console's browser relay and every util that declares it read it
from there. The same file holds the host's compose selection, the files and profiles every
compose command uses ([one compose selection per host](#one-compose-selection-per-host)).

```bash
cd ~/git-repos/routine-scheduler
[ -f .env ] || { printf 'BROWSER_CDP_TOKEN=%s\n' "$(openssl rand -hex 32)" > .env; chmod 600 .env; }
docker compose build                       # ~2–4 min (Node + claude CLI + Python deps)
RSCHED_PORT=8322 docker compose up -d       # test on a spare port, alongside the live systemd daemon
curl -s -H "Authorization: Bearer $(grep -oP '^token:\s*"?\K[^"]+' ~/.config/routine-scheduler/config.yaml | tr -d '\"')" \
     http://127.0.0.1:8322/api/status
docker inspect --format '{{.State.Health.Status}}' rsched   # starting, then healthy ~30 s in ("Health")
docker compose down                         # stop the test container
```

> The live systemd service still owns port 8321. Only run the container on 8321 **after** you have
> decommissioned that service (step 4) — otherwise two schedulers fire the same routines and both
> push to the same git remotes.

## 2. Bundle the state

```bash
deploy/bundle.sh                            # → ~/rsched-migration-<ts>.tgz  (contains secrets!)
```

`deploy/state-paths.sh` is the authority on what a migration carries, and its lists mirror the
bind mounts in `docker-compose.yml` — a data home that is mounted but unlisted would die on the
migration instead of on the recreate, which is the same loss one host later, so
`tests/test_deploy_state.py` fails on a bind the lists neither carry nor declare left out. Both
`bundle.sh` and `backup.sh` source that one file, so they cannot drift apart. What it takes:

| Path (`${RSCHED_HOME}`-relative) | Why it must travel |
| --- | --- |
| `git-repos/routine-scheduler` | the source tree self-audit edits and the daemon runs from |
| `.config/routine-scheduler` | **secrets**: `config.yaml` (tokens, endpoints, homes, `source_repo`), the Secrets store beside it, the model gateway's keys among them |
| `routines` | the routine repos, their runs, state and ledgers |
| `conversations` | interactive sessions — routine-shaped, un-versioned, irreplaceable |
| `background` | detached background runs a conversation launched, possibly mid-flight |
| `.local/share/routine-scheduler-libraries` | the library repo: `workflows/`, `rules/`, `permissions/`, `patterns/`, `utils/`, … |

Plus the homes that exist only once a feature has been used, taken when present and reported as
skipped when not (`STATE_PATHS_OPTIONAL`): `.credentials` (the key files an endpoint's
`key_env_file` names — the credential ladder's last rung, below the Secrets store, so an install
that never used one has none), `chrome-profile` (the logged-in browser —
[docs/browser-sessions.md](../docs/browser-sessions.md)), `telegram-sessions`, `signal-sessions`
and `whatsapp-sessions` (a **linked session on disk IS the credential** — there is no API key to
re-enter, so losing one unlinks the account and someone has to re-pair by phone), `.config/gh`
(`gh auth login`'s token, re-mintable only by another device flow), `.claude-daemon` (the
interactive `claude /login` token — the only credential carrying the `user:profile` scope the
subscription-quota read needs), and each **project workspace** a routine works inside.

A project workspace is mounted at its HOST path, so the paths a project's own documents name
stay true here — `git-repos/LLMSecTest_agentic` and its read-only grant folder under
`/srv/ObsidianVault/` are the first pair. Two things about carrying one. It is listed even
though nearly all of it is pushed to GitHub every run, because what the list carries is the
REST: the gitignored credentials directory, un-pushed work, and gitignored OUTPUT that no clone
brings and no cheap command regenerates — 38 MB of rendered scan reports the published page is
built from, in that repo's case. And its regenerable bulk is cut by an ANCHORED exclude naming
the workspace (`git-repos/LLMSecTest_agentic/apps`, `.../venv`), never by a bare directory name
that would silently match somewhere else. Both mounts set `create_host_path: false`: docker's
default is to invent an empty root-owned directory for a missing source, and a routine would
then read an empty grant folder as an empty grant folder rather than as a broken mount. That
guard has already earned itself: on 2026-09-20 the grant folder's source vanished, the daemon's
routine drain-and-exit restart could not come back, and the mount error named the exact missing
path instead of handing a routine an empty directory to reason from.

Three mounts are deliberately left out, so their absence is a decision rather than an oversight:
`.cache/ms-playwright` is a ~170 MB browser download `page-fetch` re-fetches on first use (bound
to survive a *recreate*, worthless in a tarball), `tor-data` is a named volume holding
regenerable guard state that means nothing on a new host, and `/srv/ObsidianVault` — the grant
folder's store — is the host's own Obsidian vault rather than this instance's state: it sits
outside `RSCHED_HOME` so the HOME-relative inventory cannot express it, and it already has
syncthing replicating it and restic snapshotting it. Mount it on the new host; the tarball does
not bring it.

On a **live instance the tarball is not a consistent snapshot.** `tar` exits 1 with warnings when
a file changes under it, which the chrome sidecar guarantees by rewriting its profile
continuously; `bundle.sh` distinguishes that from a real failure (exit ≥ 2), completes the
archive, and then names the unstable paths. Only `chrome-profile` actually matters — it is a
LevelDB store, and a torn copy restores as a signed-out browser. For a clean capture:

```bash
docker compose stop chrome && deploy/bundle.sh && docker compose start chrome
```

## Backups — a different job from migration

`bundle.sh` is a **one-shot migration** tool. Step 4 below decommissions the source host, which
is the only reason a frozen snapshot is acceptable: nothing writes to it afterwards. Used on a
schedule it is the wrong shape — `routines` and `conversations` are rewritten by every run
(~1600 files, ~90 MB a day on this instance), so the tarball is stale within minutes and a
nightly rebuild moves ~3.6 GB to capture ~90 MB.

`deploy/backup.sh` keeps **dated snapshots** of the same inventory instead:

```bash
deploy/backup.sh                                  # → /mnt/usb500/rsched-backup/snapshots/<today>
                                                  #   then mirrored to /mnt/sshd_volume1/rsched-backup
deploy/backup.sh /path/to/some/other/root         # …another LOCAL tier root
MIRROR_ROOT= deploy/backup.sh                     # the local tier alone
deploy/backup.sh --help                           # the layout, what is kept, how to restore
```

**TWO TIERS since 0.501.0** (R3204, the operator's call of 2026-11-05), and the order is the
decision. The nightly snapshot is built on the **local 500 GB USB disk** (`/mnt/usb500`), which
finishes in minutes; the **off-box share** (`/mnt/sshd_volume1`, sshfs) is then brought up to date
*from that snapshot* as a separate step that can neither fail nor delay it. The reason is measured:
the off-box target costs one round trip per FILE, ~167k files could not finish inside the unit's
`TimeoutStartSec=4h`, and nothing completed at all between 2026-11-01 and 11-05. A disk in this box
does not survive losing the box, so the off-box copy is not optional — it is second.

Two consequences worth knowing before you restore anything. **The tiers carry different things**:
the local snapshot is complete, while the off-box mirror drops run directories older than
`KEEP_RUNS_DAYS` (7) plus `.libreoffice` and each routine's `.secrets` cache — all of it
regenerable, and all of it per-file cost on a share that charges one round trip per file.

That shape was measured rather than guessed, over the 182,231 files rsync actually walks:
`runs/` older than 7 days is only **7.2%** of them, `.libreoffice` and routine `.secrets` another
**~20%**, and **69,251 loose git objects are 38%** — so the snapshot now runs `git gc --auto` over
the routine repos first (`GC_REPOS=0` switches it off), which packs those objects into a handful
of files and loses no history at all. And **each tier keeps its own
stamps**, so `rsched postdeploy` and the daemon's backup watch judge them separately and name which
one is stale — a local snapshot that completed an hour ago must never report `ok` for an off-box
copy that is a week behind.

**Both tiers refuse a target that is not on a mounted filesystem of its own.** An unplugged drive
leaves an ordinary empty directory behind, and a snapshot landing there would fill the root disk
while reporting success; the refusal is a failed backup, so the unit's `OnFailure=` push and the
health stream see it like any other. `/mnt/usb500` therefore needs a permanent mount — an
`/etc/fstab` entry **by UUID with `nofail`**, owned by the instance user, mode 700 because the
snapshots carry its secrets.

Every run writes `<root>/snapshots/<YYYY-MM-DD>` — the host's local date; a second run the same
day refreshes that day's — and `<root>/latest` points at the newest complete one. Each snapshot
is a whole copy on its own, but `rsync --link-dest` hard-links every file that did not change
since the newest earlier snapshot, so a night costs only what changed. Snapshots rather than one
mirror, because a mirror copies DAMAGE as faithfully as work: a run that wrecked state at 01:00
was copied over the last good copy at 03:30, and a deleted conversation lived in it only until
the next night.

The closing line says **what the snapshot cost**, in two figures: the bytes `rsync` reports having
transferred (summed from its own `--stats`, free — it already computed them), and how far the
share's used space moved across the run (`df` before and after). The first is the honest cost; the
second is the check on it, and it carries the alarm: a share that stopped hard-linking would make
rsync copy instead of link, so its used space would grow by a FULL snapshot while the transfer
stayed small — the run warns when the delta exceeds four times the transfer and a gigabyte. Until
0.374.2 that line was a `du -sh <yesterday> <today>` instead, which was wrong on the default share
and nowhere else: `/mnt/sshd_volume1` is `fuse.sshfs`, which gives every path a synthetic inode, so
`du` cannot recognise a hard link and counted every linked file again — it reported "14G new on the
share" for a night that transferred ~1.7 GB and moved the share's used space 539G → 540G, and spent
about seven minutes of network stat calls to get there.

A snapshot is built under a temporary name (`snapshots/.in-progress`) and takes its date only
once every home copied, so a failed or interrupted run never leaves a half snapshot that a
restore could pick or a later run could link against, and `latest` stays where it was. The next
run **carries on** in that folder rather than deleting it: what it already holds is kept, and
`--delete --delete-excluded` makes the result exactly what the home holds. On the sshfs share a
delete costs one round trip per file, and until 0.473.1 the leftover was deleted first, inside
the unit's time limit — 13 to 73 minutes of it — so one timed-out night caused the next, and from
2026-10-24 none completed. Every delete (retention, a same-day rerun's old copy, an interrupted
run's discards in `snapshots/.discard/`) now happens after the snapshot took its date. After a
**successful** run, retention keeps the **14 newest snapshots plus the newest of each of the 8
most recent older ISO weeks** — weeks that hold one, so nights the host was down cost no depth —
and deletes the rest: about ten weeks of history. A failed run deletes nothing, and no run
deletes the snapshot it just wrote. rsync's exit 24 — a file that vanished between its listing
and its copy, routine on a live instance — still completes the snapshot; any other failure
keeps none.

That includes a file the backup may not read: it runs as the host user, so one file a container
wrote as root with mode 0600 fails its home and the whole night with it. Every container that
writes a carried home therefore writes as the instance's uid (`RSCHED_UID`, 1000 by default).
The engine and `chrome` images drop to `mark` in their entrypoints, and a pulled image would get
compose's `user:`. `tests/test_deploy_state.py` fails on a writer that does neither.
A `docker compose exec -u root` that writes into a home brings the failure back. On a
`Permission denied` in the backup's journal, list the offenders with
`find ~/<home> ! -readable`, then find out which writer made them before you chown them.
Until 0.373.1 the subscription proxy this file then carried ran as root, and its 0600 files
failed `.config/routine-scheduler` from 2026-09-14 on.

Symlinks are copied as links, but **not their times** (`--omit-link-times`). The default share
is sshfs, and SFTP sets a path's times by following it on the NAS, so rsync could not time a
link there: "failed to set times on <link>: No such file or directory", exit 23. `conversations`
and the LLMSecTest workspace both hold links, so both failed night after night until 0.373.1,
and with them every snapshot. To read why a night failed, `journalctl --user -u rsched-backup`
now shows each home's rsync errors under its `FAILED` line. Before 0.373.1 those lines came from
a pipeline that had exited before journald could file them under the unit, so `-u` hid them and
only a time-window query (`journalctl --user --since …`) showed them.

It refuses to run unless the destination is on a **different device** than `$HOME`. That check is
load-bearing rather than defensive: the default target is an autofs/sshfs mount of another
machine, and when that share is down its mountpoint is an ordinary empty local directory — so the
backup would land on the very disk it is meant to survive, and report success. It also passes
`--one-file-system`, because a routine bound to a remote machine has that machine's share
sshfs-mounted at `<routine>/mnt/<name>` while it runs, and a backup firing at that moment would
otherwise copy another host's filesystem into the snapshot.

Each home is copied with `--relative`, so rsync matches the exclude list against the same
HOME-relative names tar does: an exclude anchored to a workspace (`git-repos/LLMSecTest_agentic/apps`)
cuts the same files from both, which `tests/test_backup_snapshots.py` checks by running the two
side by side. Every snapshot starts **empty** — or, carried on from an interrupted run, is given
`--delete-excluded` — so an exclude takes effect the very next night, even for a file an older
snapshot still holds; the single mirror needed that flag after a stale Chrome `SingletonLock`
survived being excluded on its first live run. A
`flock` keeps two runs from racing — a second one waits up to `LOCK_WAIT_S` (30 min) and then
FAILS, so `OnFailure=` pushes it; it used to exit 0 having taken no snapshot — and and the root is created mode 700 because it
carries `config.yaml`'s bearer tokens and the Secrets store beside it — check the mode the
script reports, since a network share may not honour it. `chrome-profile` carries the same
torn-copy caveat as the tarball, and the script says so on every run.

### Restoring

Restore with the service stopped, so nothing writes a home while it is copied back:

```bash
docker compose stop rsched          # host install: systemctl --user stop routine-scheduler
rsync -a --delete /mnt/sshd_volume1/rsched-backup/snapshots/2026-09-30/routines/ ~/routines/
docker compose start rsched
```

A snapshot holds each home at its inventory path (`routines`, `conversations`,
`.config/routine-scheduler`, …); to restore `chrome-profile`, stop the `chrome` sidecar too.
`--delete` makes the home exactly what the snapshot holds, which also removes what no snapshot
carries — `.venv`s, `__pycache__`, a workspace's excluded bulk — each of which rebuilds on first
use or by its own setup. One conversation or file is a plain `cp -a` out of the snapshot; a whole
host from nothing is `rsync -a <root>/latest/ ~/`, then step 3's `docker compose up -d --build`.
**Never edit a file inside a snapshot**: an unchanged file is ONE file, shared by every snapshot
that holds it.

### Running it nightly

`deploy/rsched-backup.{service,timer}` are systemd **user** units — 03:30 with a 15-minute
jitter, `Persistent=true` so a night the host was down runs once it is back, and a 4-hour
`TimeoutStartSec` so a wedged NAS fails the unit instead of blocking every later firing on the
lock. The bound is a wedge guard, not a target: on sshfs a run costs one round trip per FILE, so
its length follows the homes' file count (~270k on the reference host) — 49 minutes on
2026-10-07, 1h47 by 10-22 — and the 2-hour bound it had until 0.473.1 killed every night from
10-24. `readmodels/backup_state.ATTEMPT_BOUND_HOURS` must equal it (a test holds them together). The
structural cure is rsync speaking to an rsync on the NAS over ssh, where a hard link is a local
call there; that needs a key the host user may use on the NAS, which this host does not have.
They are NOT installed by anything in this repository, deliberately: the backup root is
host-specific, and a default install has nowhere correct to point. **Link them, never copy them.** The service
runs the checkout's `backup.sh`, so a script change reaches the next firing by itself — and a
copied unit does not: the reference host's copy predated 0.374.3's `OnFailure=`, so the failure
push below never existed there and six failed nights (2026-10-24 → 10-29) sent nothing. A
linked unit is the checkout's file, and systemd runs the copy it LOADED until a `daemon-reload`
— so `rsched-units-reload.path` watches `deploy/` and reloads on every change there (F1016: a
merged ssh tier once sat inert for seven hours behind `NeedDaemonReload=yes`).

```bash
cd ~/git-repos/routine-scheduler
rm -f ~/.config/systemd/user/rsched-backup{,-failed}.service ~/.config/systemd/user/rsched-backup.timer
systemctl --user link "$PWD/deploy/rsched-backup.service" "$PWD/deploy/rsched-backup-failed.service"
systemctl --user enable --now "$PWD/deploy/rsched-backup.timer"   # links it, then enables it
systemctl --user link "$PWD/deploy/rsched-units-reload.service"
systemctl --user enable --now "$PWD/deploy/rsched-units-reload.path"   # reloads on unit edits
systemctl --user start rsched-backup.service     # prove it once, then read the journal
journalctl --user -u rsched-backup.service -n 30
```

**A failed backup now says so, twice over, and the two paths fail independently.** The backup unit's
`OnFailure=` starts `rsched-backup-failed.service`, which POSTs one high-priority ntfy notification
naming the host and the `journalctl` command to read next. It takes `NTFY_URL` and `NTFY_TOPIC` from
`~/.config/routine-scheduler/secrets.env` through `EnvironmentFile=` — the same store the `ntfy` util
reads, so there is no second credential path and no secret in the unit; with neither set it logs that
and exits 0, because failing to REPORT a failure must not look like a different fault. That half is
systemd's deliberately: it still works when the scheduler daemon is down, which is exactly when a
backup failure matters. Separately the daemon reads the `.rsched-backup-completed` stamp and files a
`backup_stale` health event when the last COMPLETE snapshot is more than three days old — or at
once when an attempt (`.rsched-backup-started`, the script's first act) began after it and is
older than the unit's time limit, so a killed night is reported the next morning
(`src/rsched/daemon/watches/backup.py`), which the console's blocked-work surface renders. Before
0.374.3 neither existed: this unit failed every night from 2026-09-12 to 2026-10-01, nothing in the
product read backup state at all, and nineteen unbacked nights passed in silence until someone
happened to read the journal.

```bash
systemctl --user start rsched-backup-failed.service   # prove the push path once, on purpose
```

Needs `loginctl enable-linger <user>` or the timer only runs while someone is logged in. Point it elsewhere with a drop-in — `systemctl --user edit
rsched-backup.service`, then `Environment=RSCHED_MIRROR=…` — rather than editing the tracked unit.

## 3. On the server (192.168.0.128)

```bash
# prerequisites: Docker Engine + compose plugin, and internet (OpenRouter/Anthropic + the build).
scp ~/rsched-migration-*.tgz  <user>@192.168.0.128:~/          # from this machine

# on the server:
sudo useradd -m -u 1000 mark 2>/dev/null || true               # match the bundle's uid (or set RSCHED_UID/GID)
mkdir -p /home/mark && tar xzf ~/rsched-migration-*.tgz -C /home/mark
cd /home/mark/git-repos/routine-scheduler
docker compose up -d --build                                   # builds the image, starts on :8321
# a library repo that predates its auto-push hook gets the one hook source by hand:
install -m 0755 deploy/post-commit ~/.local/share/routine-scheduler-libraries/.git/hooks/post-commit
```

Then browse to **http://192.168.0.128:8321** (token is in the migrated `config.yaml`). The
bundle carries `.env`, so this host starts on the source host's compose selection:
`deploy/nat64.sh status` shows it. Where the line has IPv4 of its own, `deploy/nat64.sh off`
drops NAT64.

Transferring the image instead of building on the server (offline server):
```bash
# on this machine:  docker save rsched:latest | gzip | ssh <user>@192.168.0.128 'gunzip | docker load'
# then on the server:  docker compose up -d      (no --build)
```

## 4. Decommission the dev daemon — required

Once the server is verified, stop this machine's scheduler so routines don't run twice:
```bash
systemctl --user disable --now routine-scheduler.service
```

---

## What changed for the container

- **bind:** the container sets `RSCHED_BIND=0.0.0.0` (env override in `cmd_daemon`) so it serves the
  LAN without editing the mounted `config.yaml`. The token is still the only auth — keep it on a
  trusted LAN.
- **models:** anything bound to a host-local Ollama endpoint must be repointed to a reachable
  provider in the model catalog (Settings → Models), since Ollama doesn't come along into the
  container. An unused endpoint definition can stay in `config.yaml` if you re-add Ollama later.
- **OOM rank:** every engine process raises its own `oom_score_adj` to 1000 at start, inherited by
  everything a run spawns, so when the engine container's memory cgroup runs out the kernel takes
  a run rather than the daemon, whose death ends the container (`rsched/core/oomrank.py`).
- **restart:** `restart: unless-stopped` + `stop_grace_period: 20s` reproduce the old
  `Restart=always` / `TimeoutStopSec=20`. Self-audit's drain-and-exit restart just exits 0 and Docker
  relaunches it — same as before.
- **health:** compose probes the console every 30 s and reports `healthy` / `unhealthy` — a
  report, never a restart ([Health](#health)). systemd had no equivalent.

## One compose selection per host

Which files make up the project and which profiles are on belong to the HOST, so they live in the
one place Compose reads on every command run from the checkout's root — `.env` — and never in a
command's flags:

| Line in `.env` | Written by | Present while |
| --- | --- | --- |
| `COMPOSE_PROFILES=desktop` | you, once, when the agent desktops are set up ([The agent desktops](#the-agent-desktops)) | the host runs `desktop` |
| `COMPOSE_FILE=docker-compose.yml:docker-compose.override.yml:compose.nat64.yml` | `deploy/nat64.sh on`, naming the override only when it exists; `off` deletes the line | NAT64 is on ([Caveats](#caveats)) |

So `build`, `up -d`, `exec`, `logs`, `stop` and `start` take no file flag and no profile flag —
and must not be given one: either REPLACES what `.env` names instead of adding to it. A file
list — on the command line or in `COMPOSE_FILE` — also switches off Compose's auto-loading of
`docker-compose.override.yml`, which is why the list nat64.sh writes names the override itself.
A list typed by hand drops this host's memory ceilings without a word. With no `COMPOSE_FILE`
line Compose uses its own default: `docker-compose.yml`, plus the override when it exists.

Two more things undo the selection silently. A `COMPOSE_FILE` or `COMPOSE_PROFILES` exported in
the shell beats `.env`. A command run from a subdirectory finds the project by searching upward
and never reads `COMPOSE_FILE` at all.

`deploy/nat64.sh status` prints the selection and, for each container, its resolvers, its memory
ceiling and whether its config is the one the selection gives it — `config differs` means the
next `docker compose up -d` recreates it. `tests/test_deploy_selection.py` drives nat64.sh
through a stand-in `docker` that resolves the selection the way Compose does. It also fails on
any tracked file that gives a compose command a selection of its own.

## Caveats

- **Credentials are set in the UI**, not on the host — see [SETUP.md](SETUP.md). All keys, tokens,
  and util secrets go in **Settings → Secrets** (one store, injected at run time). The Claude
  subscription is reached through the separate model gateway; see
  [model gateway setup](../docs/model-gateway.md). The CLI installation is retained for
  independent library utilities, not scheduler model transport.
- **Headless browsing works out of the box.** The image carries Chromium's system libraries;
  the `page-fetch` util downloads Playwright's Chromium itself on first use (once — the
  browser cache `~/.cache/ms-playwright` is bind-mounted). That covers every util that drives a
  THROWAWAY browser. The utils that need a **logged-in** one (`job-scrape`, `job-inbox`,
  `job-apply`, `browser-session`) are served by the `chrome` sidecar instead, at
  `http://172.30.7.10:9222` — see [docs/browser-sessions.md](../docs/browser-sessions.md). Its
  profile is a bind mount and part of the migration bundle, but the sessions inside it are not
  portable off a desktop machine: signing in is a one-time human step per host.
- **Dependency changes** committed by self-audit or scheduler-builder are picked up on the next restart (`uv run`
  re-syncs from the mounted `pyproject.toml`), exactly like the systemd unit.
- **A line without IPv4 needs the NAT64 override.** `deploy/nat64.sh on` writes the
  `COMPOSE_FILE` line into `.env` with `compose.nat64.yml` last
  ([one compose selection per host](#one-compose-selection-per-host)) and runs
  `docker compose up -d`, which recreates `rsched` and `chrome` with its public DNS64 resolvers:
  IPv4-only hosts (GitHub) are reached through a translating gateway while dual-stack hosts still
  go direct. The model gateway is another repository's stack and is not touched. Every later
  compose command reads the same line, so a rebuild keeps the resolvers. The script refuses,
  changing nothing, while a service that has a container here is outside the selection — on a
  host running the agent desktops, while `.env` lacks `desktop` in `COMPOSE_PROFILES`.
  `deploy/nat64.sh status` shows the selection and each
  container's resolvers. Turn it `off` the day IPv4 returns: a third party's gateway then sees
  the destination of every IPv4-only call for no benefit.
- **Host mounts (`/mnt`, `/srv`, `/tmp`) are bind-mounted with `rslave` propagation** so the
  fs-roots picker can offer USB disks / NAS mounts, including ones mounted on the host AFTER the
  container started (F190: without the bind, the daemon's mount namespace has no `/mnt` at all
  and the picker shows an explained empty state). Takes effect on the next `docker compose up -d`;
  drop a volume line if the host has no such directory.
- **The committed `docker-compose.yml` is this instance's**, host mounts and project workspaces
  included (`git-repos/LLMSecTest_agentic` and its grant folder). Another host's extra paths —
  a project share, a document vault (cf. R35, where a clarify run could not read
  `/mnt/sshd_volume1/...`) — and its resource ceilings go in a `docker-compose.override.yml`,
  which is gitignored, so an update never clobbers them. Compose merges it by itself only while
  nothing names the file list. nat64.sh's list names it; a list typed by hand does not. Neither
  did the first version of nat64.sh: every container ran without a memory limit from 2026-09-27
  until the 0.372.1 deploy. Create or delete the override while NAT64 is on, then run
  `deploy/nat64.sh on` again, so the list follows. A path
  must ALSO be granted to the routine as an fs-root (the routine's Filesystem roots) before a run
  may read it; a bind mount alone makes it visible to the container, not to the sandboxed run.

## The image

Every image is built here — `Dockerfile` (the engine), `deploy/Dockerfile.chrome`,
`deploy/Dockerfile.tor` and `deploy/Dockerfile.desktop` — and none is pulled as is. **Every image
any of them reads is pinned by digest, its tag kept beside it** (resolved 2026-10-01; the full
digests live in the files; Debian 13 `trixie` since 2026-12-09):

| Pin | What it is | Used for |
| --- | --- | --- |
| `python:3.12-slim-trixie@sha256:5b5fe805…` | Python 3.12.16 on Debian 13 | the engine's base |
| `node:24-trixie-slim@sha256:83079001…` | Node 24.23.0, npm 11.21.3 | the engine copies `node`, npm, npx, corepack and the headers out of it |
| `ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0…` | uv 0.13.15 | the engine copies `uv` and `uvx` out of it |
| `debian:trixie-slim@sha256:a29215f6…` | Debian 13 | the `chrome` and `tor` bases, and the desktop sidecar |

A tag moves — `python:3.12-slim-trixie` is re-pushed for every Debian point release and Python
patch — so a rebuild used to start from whatever had been pushed that day, and two builds of one
commit could differ with nothing in the repository to say why. A digest makes the base a diff.
Docker reads only the digest when both are given; the tag records what it was resolved from. Each
digest is the image INDEX, which covers every platform, so the same line still builds on amd64
and arm64. The two images the engine only copies from are build stages of their own, so they are
pinned on FROM lines like the base, and `tests/test_deploy_image.py` holds every FROM, every
`COPY --from` (a stage name, never an image) and any image compose would pull to that shape.

Deliberately NOT pinned: the apt packages (installed from the live Debian mirror at build time,
so they carry that day's security fixes), Google Chrome (the stable channel — the sites the
browser utils read score its version) and the `claude` CLI (`npm install -g`, newest at build).

The price of a pinned base is that it no longer picks up Debian or Python security rebuilds by
itself. Bump on a schedule — monthly is plenty — and whenever a CVE in the base matters.

### Node 24 LTS

Copied out of the official `node` image instead of installed from NodeSource's apt repository: the
binary is the nodejs.org release build, whose GPG-signed checksum that image verified when it was
built, and the digest pins those bytes — no third-party repository, no `curl | bash` installer. It
lives at `/usr/local/bin/node` (NodeSource put it at `/usr/bin/node`); nothing in this repository
or the library calls it by an absolute path, and a routine's own notes that say "`/usr/bin/node` is
v20" describe the old image. What runs on it:

- **the `claude` CLI's install.** `@anthropic-ai/claude-code` is a native binary now, placed by the
  package's npm postinstall, and the package declares `engines.node >=22` — the Node 20 this
  replaced was already below it. The postinstall is allowed by name (npm 11 warns that install
  scripts are "not yet covered by allowScripts"), and the build runs `claude --version`, so a
  postinstall that silently left the package's stub in place fails the build instead of the
  `claude` util's first call.
- **`node --check`,** the JS syntax gate of library utils: `code-search` (`sym check`, which
  self-audit runs over the console's ES modules) and `html js-check` (inline scripts).
- **what runs start themselves:** a routine's own JS test harnesses, and npm builds — a project
  whose `engines` floor is 22 no longer needs its own Node fetched into `/tmp`.

Not Playwright: its Python wheel carries its own Node driver. Node 24 is maintained until April
2028; moving to the next LTS is a decision, made in the Dockerfile's tag and `NODE_MAJOR` in
`tests/test_deploy_image.py` together.

### Bumping a digest

```bash
docker buildx imagetools inspect node:24-trixie-slim | sed -n 's/^Digest: *//p'
```

That prints the INDEX digest — the one to pin. The per-platform digests listed under `Manifests:`
are not: pinning one of those ties the build to a single architecture. Replace what follows
`@sha256:` on the FROM line, keep the tag, then
[rebuild and verify](#rebuilding). To see every pin beside what its tag resolves to today:

```bash
grep -h '^FROM ' Dockerfile deploy/Dockerfile.* | awk '{print $2}' | sort -u | while read -r pin; do
  printf '%s\n    now %s\n' "$pin" "$(docker buildx imagetools inspect "${pin%@*}" | sed -n 's/^Digest: *//p')"
done
```

A MAJOR move changes the tag as well, and each one has a second place that moves with it: Python
with `.python-version` (`tests/test_policy.py` holds the two together), Node with `NODE_MAJOR`,
Debian (`trixie` → its successor) in every Dockerfile that names it — the desktop GUEST stage
is its own release (docs/desktop-sessions.md) and moves on its own.

### Rebuilding

```bash
cd ~/git-repos/routine-scheduler
deploy/nat64.sh status                      # the selection both commands read; what runs now
docker compose build                        # all three images: rsched, chrome, tor
docker compose exec -u mark rsched /opt/rsched-venv/bin/rsched drain   # pause scheduling, wait for in-flight runs (F746)
docker compose up -d                        # recreates each container whose image or config changed
docker compose exec -u mark rsched /opt/rsched-venv/bin/rsched drain --resume   # lift the pause the drain left in place
docker compose exec -u mark rsched /opt/rsched-venv/bin/rsched postdeploy   # the live instance, checked + recorded (below)
```

Both run bare, from the checkout's root: they read this host's files and profiles from `.env`
([one compose selection per host](#one-compose-selection-per-host)), so the rebuilt fleet keeps
the override's memory ceilings, the NAT64 resolvers while they are on, and `desktop` on a host
that runs it. A file
flag or a profile flag here would replace that selection for the one command.

The CLI is named by its full path because the image does not put `/opt/rsched-venv/bin` on
`PATH`: a bare `rsched` inside `docker compose exec` is not found. `-u mark` keeps what it
writes owned by the instance's uid.

For a NEW IMAGE, `up -d` replaces the running `rsched` process — unlike a code change, which it
never reloads (CLAUDE.md, "Deploy") — and any routine running at that moment goes with it. That
is what `rsched drain` above is for: it pauses scheduling and waits for the in-flight runs, so
the recreate interrupts nothing, and it exits non-zero naming what is still running (chain it
with `&&` and the deploy stops instead of eating a run). Restarting WITHOUT draining is survivable
but not free: the run is re-opened at the next boot (F746) and any child run it had in flight is
lost. 79 runs over 50 boots were orphaned this way before the drain existed. The browser's profile and tor's
state survive the recreate (a bind mount and a named volume). Then:

```bash
docker inspect --format '{{.State.Health.Status}}' rsched   # starting, then healthy (below)
docker compose exec -u mark rsched node --version           # v24.x
docker compose exec -u mark rsched claude --version         # the CLI answers
docker compose exec -u mark rsched uv --version             # uv 0.13.15
docker compose exec -u mark rsched gh --version             # its apt repository was read
```

`-u mark` is the runtime user: an `exec` as root is how root-owned files landed in mark's caches
before ([When the console goes slow](#when-the-console-goes-slow)).

### After the deploy — verify the LIVE INSTANCE

Everything above this line verifies a BUILD ARTEFACT: the image answers, node is v24, the CLI is
installed. None of it says the instance now serving is healthy, or that what it serves is what you
built. That gap is where this project finds most of its defects — nine of 2026-10-01's releases say
"found while deploying" — and until R2428 the inspection was unwritten, had no checklist and left
no record. It is one command now, and it is read-only against the box:

```bash
docker compose exec -u mark rsched /opt/rsched-venv/bin/rsched postdeploy   # host install: uv run rsched postdeploy
```

One line per check, then a summary. **Exit 1 means act before you walk away**; a NOTE is
information and keeps the exit code green, so this is safe to chain after the deploy.

| Check | Reads | A FAIL means |
| --- | --- | --- |
| `served-identity` | `/api/status` at `--url` (default `http://127.0.0.1:<config port>`) | nothing answered, and the line says which kind of nothing: refused (wrong host, or the container is down), a timeout (up but busy — asked again every 5 s for up to a minute first, since a just-restarted daemon is swamped by reconnecting console tabs), a refused token, a server error, a mistyped url. Nothing below it is a verdict then. **The address and where it came from are printed with every run**, because 0.374.0 was a deploy script driving the wrong host's Docker daemon (~5.2 GB built locally) |
| `build-skew` | the version `/api/status` serves vs `__version__` in the checkout, plus the daemon's own `build_skew` | the deploy did NOT relaunch the process. `docker compose up -d` compares the CONFIG, finds no drift because the source is bind-mounted, and no-ops — a green `compose config` and `Container rsched Running` both look like success |
| `backup-freshness` | `.rsched-backup-completed` under `$RSCHED_MIRROR` / the default root, via `readmodels/backup_state.staleness` | no COMPLETE snapshot inside the window, or an attempt since then that did not complete — **or no readable record at all**, which is equally a FAIL here: `rsched-backup.service` failed 19 nights (2026-09-12 → 10-01) and the defect was the ABSENCE of an indicator, not a broken one |
| `state-path-ownership` | every home the daemon writes (`routines`, `conversations`, `background`, the library, `.config/routine-scheduler`) and the files under them | a path is owned by a uid the daemon cannot write as. One root-owned 0600 file fails its whole home for `backup.sh`, which reads every home as the host user — and a failed home keeps **no snapshot that night** (0.373.1, the root-run subscription-proxy sidecar this file then carried, every night from 2026-09-14) |
| `model-chain-depth` | every routine's model roles and the server's own pointers, via `rolechecks.chain_problems` | never a FAIL: a NOTE counts the roles with no fallback outside their own failure domain, or says the model catalog could not be read |

The reference uid is **whoever owns `routines_home`**, never `id -u`: an `exec` without `-u mark`
runs as root, and then every root-owned file would compare equal and the check would pass on
exactly the instance it exists to catch.

Each session appends one row to `~/routines/.control/postdeploy.jsonl` — timestamp, URL, version,
build, a verdict per check, and the summary line — so "when did this last look clean" is a
question with an answer:

```bash
tail -n 3 ~/routines/.control/postdeploy.jsonl | python3 -m json.tool
```

`--no-record` prints the checklist and writes nothing. `--url` points it at another instance (the
address is printed with the verdicts, so a session can never be silently about the wrong machine).
The command never restarts and never fixes anything: each of the four defects above needed a
different fix, so the verdict is yours.

## Health

The `rsched` service carries a compose healthcheck: every 30 s, `curl` inside the container asks
for `http://127.0.0.1:8321/manifest.webmanifest`. That route is the app's own and takes no token
by design — a browser fetches a manifest without credentials — so no credential is stored in the
compose file or the image to probe it. It lives in compose, beside the restart policy, so a retune
is a `docker compose up -d`, not a rebuild. The states:

- **`starting`** — no probe has answered yet. The port opens only at the END of a boot (`uv run`'s
  re-sync after a dependency change, the one-shot migrations, the seed sync, the library
  adoption; on a fresh host, the library clone), so misses in the first 5 minutes
  (`start_period`) do not count. A normal boot reads healthy at the first probe, ~30 s in.
- **`healthy`** — the console answered its last probe. It says the web app SERVES — not which
  code is live (`build` on `/api/status` says that) and not that the scheduler is ticking.
- **`unhealthy`** — three probes in a row failed after the start period, about 1.5 minutes of
  silence: the process is up and the console does not answer, which is a starved threadpool or a
  wedged event loop more often than a crash. **Docker does not restart it** — `restart:
  unless-stopped` acts only when the process EXITS — so read why before you bounce it:

  ```bash
  docker inspect --format '{{json .State.Health}}' rsched | python3 -m json.tool   # the last 5 probes, in curl's words
  ```

  then [measure the slowness](#when-the-console-goes-slow) — a restart throws that evidence away.
- **no health at all, `Exited`** — the container is not running. Docker gives up on a failed
  START after one try (a vanished bind source is the one that has happened): `docker ps -a`, then
  check every bind source exists before starting it again.

## HTTPS for the console (Web Push needs a secure context)

The console serves plain HTTP on `:8321`. Most of it works that way — the API, the live streams,
the browser screen — with TWO exceptions, both properties of the URL rather than of the network:
**Web Push needs a secure context**, and **OAuth providers refuse a redirect to a plain or
private-IP address** (Google answers `device_id and device_name are required for private IP` for
`http://<lan-ip>:8321/oauth/callback`, which blocks every Google connect). A VPN gives you REACH,
not a secure context, so neither works over `http://<lan-ip>:8321`.

To get push and OAuth working, terminate TLS in front of the port and point the instance at the
result:

1. A DNS name for the instance — a DynDNS name is enough; a public IPv4 is not
   required if the name resolves inside your VPN.
2. A TLS-terminating reverse proxy in front of `127.0.0.1:8321` with a certificate for
   that name. **This compose file ships no proxy**: which one, and where its certificate
   comes from, is host-specific, so it is yours to run.
3. Set `public_url` to that https BASE (no path) in **Settings → server process**. It is
   also the OAuth redirect target — providers are sent to `<public_url>/oauth/callback`
   and most refuse a non-https redirect URI — so OAuth connections need this same step.
4. Subscribe each device under **Settings → Notifications**.

Whatever terminates TLS must pass `X-Forwarded-Proto`: the app reads it to decide the
`secure` flag on the browser-screen cookie (`web/api_browser_view.py`), because behind a
proxy the request it sees is plain `http`.

**This host** (since 2026-10-29): `https://rsched.markwernsdorfer.com`, a CNAME to the router's
DDNS name, served by the `send-caddy` container that already owns ports 80/443 (`~/send/Caddyfile`,
Let's Encrypt), proxying to `192.168.0.128:8321`. It answers the home network and VPN only — any
other source gets a 404. A LAN or VPN client reaches it through the router's hairpin NAT, which
rewrites its source to the WAN IP, so the allow-list is `192.168.0.0/24` plus the WAN IP, and the
`rsched-wan-allow` user timer (`~/send/wan-allow.sh`, every 5 min) rewrites that IP when the DDNS
name moves. `private_ranges` is deliberately not used: docker's userland proxy hands requests over
from a 172.x bridge address.

## The browser test container

The browser suite (`-m ui`, and the release gate's browser stage) runs in the `uitest` service,
never in the engine container. It launches a Chromium per xdist worker, and beside the daemon
that meant one memory cgroup holding the daemon, four test workers, four Playwright drivers and
~25 Chromium processes: the kernel's OOM killer took the DAEMON eight times between 2026-10-22
and 2026-10-30, and since the daemon is the container's main process each kill ended the
container and orphaned every live run (`journalctl -k | grep 'Memory cgroup out of memory'`
shows them). In `uitest` a suite that runs out of memory loses a test worker and its gate says
so.

It is the engine image (`rsched:latest`, built by the `rsched` service — so build that first)
with one process, `deploy/uitest/runner.py`, which runs the jobs the gate drops into
`<checkout>/.uitest-jobs` from inside the engine container. It mounts the checkout and a
read-only browser cache, nothing else. Give it its own ceiling in the host's
`docker-compose.override.yml`. The suite runs FOUR browser workers (`tests/browsersource.py`
`BROWSER_WORKERS`), re-measured as a whole-suite peak of 2.44 GB under this 4 GiB ceiling; an
earlier harness held far more per worker, and four then had Chromium OOM-killed 153 times in
one week (D238 cut it to two). Raise the worker count only with a full-suite peak measured
inside this cgroup, and the ceiling only on a host with the memory to spare. The container's cap does not protect the
HOST: a gate started while the host is short can still drive a global OOM, so every test session
waits until `MemAvailable` covers it (`tests/memgate.py`). This host's other big consumers are
bounded too (2026-11-05): tagfs.service at `MemoryHigh=3G`/`MemoryMax=4G`
(`~/.config/systemd/user/tagfs.service.d/memory.conf`), and the llm-interfaces cliproxy and
cache-marker sidecars raised to 768m/384m after they were OOM-killed at their own caps:

```yaml
  uitest:
    mem_limit: 4g
    memswap_limit: 5g
```

```bash
cd ~/git-repos/routine-scheduler
docker compose up -d uitest
docker logs rsched-uitest | tail     # "uitest runner: serving …/.uitest-jobs"
docker compose exec uitest /opt/rsched-venv/bin/python -m pytest -q -m ui   # by hand
```

With the container down, a release gate reports its browser stage `unavailable` and names the
`up -d` above — never `red`.

**What the ceiling should be, measured rather than guessed.** Every job the runner finishes
comes back with the peak of THIS container's own memory cgroup for that job's duration
(`deploy/uitest/cgroupmem.py`, carried in the job's `result.json`), and `submit.py` prints it
after the job's output, so it is in the stage log the gate keeps:

```
uitest memory: {"peak_bytes": 3221225472, "limit_bytes": 4294967296,
                "peak_pct_of_limit": 75.0, "bound": "lower", "samples": 1180,
                "cgroup_lifetime_peak_bytes": 3650722816, "lifetime_pct_of_limit": 85.0,
                "proves_no_oom": false}
```

It is read INSIDE `uitest`, because the gate runs in the engine container and cannot read a
sibling's cgroup. `bound` says how to take the number: `exact` (the kernel's `memory.peak`,
successfully reset for this job, so the mark is the job's own), or `lower` (`memory.current`
sampled every 0.5 s, because that reset did NOT happen — a spike between two samples is missed,
so the number bounds the job from below). **On this host it is always `lower`**: the container
mounts `/sys/fs/cgroup` read-only, so writing `0` to `memory.peak` fails `[Errno 30]` and the
kernel's mark covers the container's whole life rather than one job. A sampled reading therefore
carries that mark too, as `cgroup_lifetime_peak_bytes` / `lifetime_pct_of_limit` — an upper bound
on the job, beside the lower bound that is the job's own. `upper` is what a reading looks like
when the mark was read but could be attributed to nothing (a second job in the same container
cgroup with no `memory.current` to poll). No line at all means not measured: an older runner, or
a cgroup it could not read — never zero.

Until 0.501.0 the refused reset fell through to the kernel's lifetime mark with `samples: 0`
instead of sampling, so **every** reading this container produced described the container's whole
life and attributed nothing to the stage — which is why a week of gates left no usable uitest row
even though the instrument was shipped and running.

It can say "this stage peaked at N GB of its M GB ceiling". It can NEVER say "no OOM occurred":
a restart starts a fresh cgroup, and the kill leaves nothing in these files. That question is
the host's alone — `journalctl -k | grep 'Memory cgroup out of memory'`. Set `mem_limit` from a
week of these peaks, not from one run.

## The agent desktops

Opt-in per host (`docs/desktop-sessions.md` says what they are). The host needs hardware
virtualisation (`ls -l /dev/kvm`) and RAM for `RSCHED_DESKTOP_MAX_VMS` × `RSCHED_DESKTOP_MEM_MB`
(defaults 2 × 3072 MiB) on top of everything else; add a `mem_limit` for the `desktop` service
to this host's `docker-compose.override.yml` with that headroom.

```bash
cd ~/git-repos/routine-scheduler
# two DIFFERENT tokens; the entrypoint refuses to start with either missing or with them equal
grep -q '^DESKTOP_VM_TOKEN=' .env || printf 'DESKTOP_VM_TOKEN=%s\n' "$(openssl rand -hex 32)" >> .env
grep -q '^DESKTOP_OPERATOR_TOKEN=' .env || printf 'DESKTOP_OPERATOR_TOKEN=%s\n' "$(openssl rand -hex 32)" >> .env
# add `desktop` to the host's profile list (keep whatever is there)
if grep -q '^COMPOSE_PROFILES=' .env; then sed -i 's/^COMPOSE_PROFILES=\(.*\)$/COMPOSE_PROFILES=\1,desktop/' .env
else echo 'COMPOSE_PROFILES=desktop' >> .env; fi
docker compose build desktop          # ~3 min: the guest OS, its disk image, the VMM
docker compose up -d desktop
docker logs rsched-desktop | tail     # "[broker] listening on … — 2 slot(s)"
```

Then put the SAME two values into **Settings → Secrets** under the same names: the console's
relay reads both, and a routine is granted `DESKTOP_VM_TOKEN` — never the operator's. Like every
code change, a rebuild of the guest only reaches a desktop at its next boot: `gu desktop stop`
from the routine, or the console's Stop, starts the next one on the new image.

## KVM for runs

Opt-in per host, like the desktops, and for the same reason: a `devices:` entry naming a device
the host lacks makes the container fail to START, and Docker's restart manager gives up after one
failed start — so the core service's tracked compose file carries no such entry. A host with
hardware virtualisation (`ls -l /dev/kvm`) that wants its RUNS to reach KVM — the per-call
micro-VM a selected util call boots under `vm_isolation:` (docs/sandboxing.md) — maps the device in its own
`docker-compose.override.yml`, which compose merges into the `rsched` service's list:

```yaml
services:
  rsched:
    devices:
      - /dev/kvm
```

The device keeps the HOST's group id, which names nothing in the image, so a bare map is not
enough: `deploy/docker-entrypoint.sh` gives that gid a name and adds `mark` to it before dropping
root (the desktop entrypoint's own fix), and the daemon and every run it spawns inherit the group.
`/dev` is read-write inside the Landlock jail (`sandbox.SYSTEM_RW`), so a util, script or `shell`
command can open it. The change needs the container RECREATED (`docker compose build rsched`,
then `docker compose up -d rsched`), which kills live runs — `rsched drain` first. Check it from
a process with the daemon's groups: `docker exec rsched gosu mark sh -c 'id; test -r /dev/kvm -a
-w /dev/kvm && echo kvm ok'`. The image itself carries the rest of the guest path —
`cloud-hypervisor` and `ch-remote` (pinned static releases), `virtiofsd`, which serves a run's
roots into a guest and is Debian's own package, the one the desktop sidecar runs, and the guest
itself under `/opt/rsched-vm` (Debian's cloud kernel and a busybox initramfs, built by
`deploy/microvm/build-guest.sh`). The host needs KVM and nothing else: virtio-fs is a guest
driver, and `virtiofsd` belongs beside the hypervisor, in the container.

A guest's NETWORK needs the three entries the tracked compose file gives `rsched` — `/dev/net/tun`,
`NET_ADMIN` and `net.ipv4.ip_forward=1` — every Linux host has the tun device, so they are safe
there. The entrypoint uses them as root to make the taps (`rsvm0`…, `RSCHED_VM_TAPS`, default 6),
the NAT and a DNS forwarder (`deploy/microvm/net-setup.sh`) before dropping to `mark`, who never
holds the capability. Check: `docker exec rsched ip -br link | grep rsvm`. Without them every
selected call says on its stderr that it ran in the jail instead.

## When the console goes slow

Measure before guessing. Every read model on this instance answers in well under a second in
isolation, so a request over two seconds is queueing or contention, and the daemon now records
both halves of that:

```bash
TOKEN=$(grep -oP '^token:\s*"?\K[^"]+' ~/.config/routine-scheduler/config.yaml)   # quoted or not
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8321/api/debug/slow      # the last 50 slow requests
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8321/api/debug/threads   # every thread's stack, in-flight count, threadpool tokens
docker logs rsched --since 1h 2>&1 | grep "slow request"
```

Both debug routes take the operator's primary token only. For a native sample of the whole
process (C frames included), the container carries `SYS_PTRACE` for exactly this. It runs as
root, which ptrace needs — so with root's OWN uv cache: a root `uvx` in `mark`'s cache leaves
root-owned entries that fail every util call in the instance until the entrypoint repairs them
at the next start (2026-08-26):

```bash
docker exec -e HOME=/root rsched sh -c 'uvx py-spy dump --pid $(pgrep -f "rsched daemon" | tail -1)'
```

