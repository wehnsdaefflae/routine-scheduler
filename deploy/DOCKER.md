# Running rsched in Docker + migrating to another host

The container is the **engine environment only** — Python + `uv` + `git` + Node 24 LTS + the
`claude` CLI, every base image pinned by digest ([The image](#the-image)).
Everything mutable is **bind-mounted**, so the whole system moves as a tarball of those directories
and the container itself stays disposable. Every data home is a bind for that reason: one that
isn't dies in the container's writable layer on the next recreate.

Compose defines three **sidecar services**, for the same reason each time: the engine image stays
engine-only and the daemon supervises no second process. `docker compose build` builds every image
(the engine, `tor`, `chrome`, and `machine` on a host that runs it); compose pulls none.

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
- **`machine`** (`deploy/Dockerfile.machine`, built from the engine's image, behind the `machine`
  profile) — the one virtual machine for routines set to run in it, each as a Linux user of its
  own, and for the screens of those that have one. It needs `/dev/kvm` and an AppArmor profile loaded on
  the host. Its disks under `${RSCHED_HOME}/machine` are deliberately NOT carried — see
  [The machine](#the-machine) and `docs/machine.md`.

**No model transport runs here.** Every model call leaves through a separate gateway stack,
[llm-interfaces](https://github.com/wehnsdaefflae/llm-interfaces) — Otari on the docker host's
`:4000`, with the CLIProxyAPI that holds the subscription logins beside it on `:8318` — which the
engine reaches on the bridge address `172.17.0.1`. Its state, logins included, is that stack's to
carry and back up; see [model gateway setup](../docs/model-gateway.md).

### Two homes and an account

The home on the host, the home inside the containers and the account the containers work as are three
settings, all in `.env`:

| Variable | What it is | Default |
| --- | --- | --- |
| `RSCHED_HOME` | the HOST directory every data home lies under | the home of the user who runs compose (`$HOME`; under `sudo` that is root's, so set it) |
| `RSCHED_CONTAINER_HOME` | the home of that account inside the containers | `/home/operator` |
| `RSCHED_CONTAINER_USER` | the images' account, which the daemon and every run work as | `operator` |

Routines and config bake absolute container paths, so an instance keeps the container home it
started with: **an existing instance names it in `.env` before its next `up`**, or its containers
look for the data under the default. The images are built for that home (build argument
`CONTAINER_HOME`, which compose passes): after changing it, run `docker compose build`. The engine
refuses to start in an image built for another home.

The account's name is built in the same way (build argument `CONTAINER_USER`), and each image writes it
to `/etc/rsched-user`, where its scripts read it. Outside the image only the account's uid counts
(`RSCHED_UID`, 1000 by default), so the commands here say `-u 1000`: put your own number there if you
set another. An instance that names another account in `.env` than its engine image was built with is
refused at the start, and told to rebuild. The browser needs no such check: nothing
they mount or serve carries the name.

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
`tests/deploy/test_deploy_state.py` fails on a bind the lists neither carry nor declare left out. Both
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
(`gh auth login`'s token, re-mintable only by another device flow), and `.claude-daemon` (the
interactive `claude /login` token — the only credential carrying the `user:profile` scope the
subscription-quota read needs). A host adds its own **project workspaces** to that list
([Project workspaces](#project-workspaces)).

Four mounts are deliberately left out, so their absence is a decision rather than an oversight:
`.cache/ms-playwright` is a browser `page-fetch` downloads again on first use; `machine` holds
the machine's disk images, multi-GB files that change whenever it is used, and its suspended memory; `.local/share/rsched-vm/machine` is the broker's
socket and key, made anew at a start; and `tor-data` is a named volume of regenerable guard state that
means nothing on a new host. A folder an override mounts from outside `RSCHED_HOME`, such as a document
store under `/srv`, is the host's and not this instance's state: mount it on the new host, the tarball
does not bring it.

On a **live instance the tarball is not a consistent snapshot.** `tar` exits 1 with warnings when
a file changes under it, which the chrome sidecar guarantees by rewriting its profile
continuously; `bundle.sh` distinguishes that from a real failure (exit ≥ 2), completes the
archive, and then names the unstable paths. Only `chrome-profile` actually matters — it is a
LevelDB store, and a torn copy restores as a signed-out browser. For a clean capture:

```bash
docker compose stop chrome && deploy/bundle.sh && docker compose start chrome
```

### Project workspaces

A folder one instance's routines work inside is that host's own, so the tracked files name none.
Three untracked places do, and the checkout carries all three to a new host:

1. **The binds**, in `docker-compose.override.yml`, which Compose merges into the tracked file. A
   workspace is mounted for the engine and, on a host that runs the machine, again for
   `machine` with the same mode; so is a read-only folder beneath `/srv`, which the machine's `/srv`
   bind would otherwise make writable. `create_host_path: false` on each: by default Docker invents
   an empty root-owned directory for a missing source, which a routine would read as an empty folder
   rather than as a broken mount.

```yaml
services:
  rsched:
    volumes: &workspaces
      - type: bind
        source: ${RSCHED_HOME}/git-repos/project-a
        target: ${RSCHED_CONTAINER_HOME}/git-repos/project-a
        bind: { create_host_path: false }
      - type: bind
        source: ${RSCHED_HOME}/git-repos/project-b
        target: ${RSCHED_CONTAINER_HOME}/git-repos/project-b
        read_only: true
        bind: { create_host_path: false }
      - type: bind
        source: /srv/documents/project-a
        target: /srv/documents/project-a
        read_only: true
        bind: { create_host_path: false }
  machine:
    volumes: *workspaces
```

2. **The folders a user of the machine may be given**, in `.env`: the container paths of
   those workspaces, joined by `:`. Compose adds them to the product's own list. A folder beneath `/srv` or `/mnt` needs no
   entry.

```bash
RSCHED_WORKSPACE_ROOTS=/home/operator/git-repos/project-a:/home/operator/git-repos/project-b
```

3. **What a backup and a bundle carry of them**, in `deploy/state-paths.instance` (or the file
   `RSCHED_STATE_PATHS_FILE` names). List a workspace even when its repositories are pushed: the copy
   carries the rest, which is gitignored credentials, un-pushed work and output nothing cheap
   regenerates. Cut its regenerable bulk by an exclude anchored to the workspace; a bare name is
   refused, because it would match in every home. A line that is neither form stops the backup.

```
carry   git-repos/project-a
exclude git-repos/project-a/venv
carry   git-repos/project-b
```

`bash deploy/state-paths.sh` prints the whole inventory, sorted, so two of them compare with `diff`.

**Check a change to any of these before it reaches a container.** This prints one digest per part of
the resolved config, never the config, which holds the tokens:

```bash
docker compose config --format json | python3 deploy/config-digest.py
```

A service whose digest is the same before and after gets the same container. A service's `build`
line is apart, because it takes effect only at the next `docker compose build`.

## Backups — a different job from migration

`bundle.sh` is a **one-shot migration** tool. Step 4 below decommissions the source host, which
is the only reason a frozen snapshot is acceptable: nothing writes to it afterwards. On a schedule
it is the wrong shape — every run rewrites `routines` and `conversations`, so the tarball is stale
within minutes and each rebuild moves everything to capture a small change.

`deploy/backup.sh` keeps **dated snapshots** of the same inventory instead:

```bash
deploy/backup.sh                                  # → $RSCHED_BACKUP_LOCAL/snapshots/<today>
                                                  #   then mirrored to $RSCHED_MIRROR
deploy/backup.sh /path/to/some/other/root         # …another LOCAL tier root
MIRROR_ROOT= deploy/backup.sh                     # the local tier alone
deploy/backup.sh --help                           # the layout, what is kept, how to restore
```

**Two tiers, and the order is the decision.** The nightly snapshot is built on a **local disk**,
which finishes in minutes; the **off-box copy** is then brought up to date *from that snapshot*, as a
separate step that can neither fail nor delay it. A disk in this box does not survive losing the box,
so the off-box copy is not optional — it is second. With `RSCHED_MIRROR_SSH` set it goes through ssh
sessions, with an rsync at the far end; without that it is written through the mounted share, where on
sshfs every FILE costs a round trip.

### Where the backups go

The disk, the share, the login and the key are one host's own, so no tracked file names them. They are in
`deploy/backup.instance`, untracked, which the unit, the script run by hand and the daemon's freshness
check all read. The checkout carries it to a new host:

```bash
install -m 600 deploy/backup.instance.example deploy/backup.instance   # then edit it
```

| Setting | What it is | Not set |
| --- | --- | --- |
| `RSCHED_BACKUP_LOCAL` | the local tier's folder, such as `/mnt/backup-disk/rsched-backup` | no snapshot; the script exits 78 |
| `RSCHED_MIRROR` | the off-box folder as THIS host sees it, where the freshness check looks for its stamps | the local snapshot is taken, then the script exits 78 |
| `RSCHED_MIRROR_SSH` | `user@host` to send the off-box tier to, such as `backup@192.0.2.10` | written through the mounted share |
| `RSCHED_MIRROR_SSH_ROOT` | that folder as the far end spells it | the same path as `RSCHED_MIRROR` |
| `RSCHED_MIRROR_SSH_KEY` | the identity file, as an absolute path | ssh's own choice |

**A tier nobody configured is a failed night, never a quiet one**: the unit fails, its `OnFailure=` push
goes out, `backup-attempts.jsonl` records the tier as `refused`, and `rsched postdeploy` names the
missing setting. An instance that wants the local tier alone says so with an empty `RSCHED_MIRROR=`.
Each value is plain, without quotes, spaces, `~` or `$HOME`, because the file's readers treat those
differently; the script refuses a line it cannot read. A variable in the environment of a run by hand wins
over the file (`RSCHED_BACKUP_SETTINGS_FILE` names another file), and one that names another off-box
folder (`MIRROR_ROOT` or `RSCHED_MIRROR`) also leaves out the file's ssh settings, which lead to its own.

**The tiers carry different things.** The local snapshot is complete. The off-box one leaves out run
directories older than `KEEP_RUNS_DAYS` (7), `.libreoffice` and each routine's `.secrets` cache, to
keep the number of files down. For the same reason the script first packs the loose git objects of
every routine repository (`GC_REPOS=0` switches it off), which loses no history.

**Each tier keeps its own stamps**, so `rsched postdeploy` and the daemon's backup watch judge them
separately and name the one that is stale. What each attempt cost, and how it ended, is one line in
`~/routines/.control/backup-attempts.jsonl` — a night that failed or was killed included.

**Both tiers refuse a target that is not on a mounted filesystem of its own.** An unplugged drive or
a share that is down leaves an ordinary empty directory behind, and a snapshot landing there would
fill the root disk while reporting success. A refused local tier is a failed backup, which the
unit's `OnFailure=` push and the health stream see like any other; a refused off-box one is
recorded. The local disk therefore needs a permanent mount — an `/etc/fstab` entry **by UUID with
`nofail`**, owned by the instance user, mode 700 because the snapshots carry its secrets.

Every run writes `<root>/snapshots/<YYYY-MM-DD>` — the host's local date; a second run the same
day refreshes that day's — and `<root>/latest` points at the newest complete one. Each snapshot
is a whole copy on its own, but `rsync --link-dest` hard-links every file that did not change
since the newest earlier snapshot, so a night costs only what changed. Snapshots rather than one
mirror, because a mirror copies DAMAGE as faithfully as work.

The closing lines say **what the snapshot cost**: the bytes `rsync` reports having transferred, and
how far the root's used space moved. The second is the check on the first: a share that stopped
hard-linking grows by a FULL snapshot while the transfer stays small, and the run warns when the
growth exceeds both four times the transfer and a gigabyte. (`du` cannot answer this on sshfs, which
gives every path an inode of its own.)

A snapshot is built under a temporary name (`snapshots/.in-progress`) and takes its date only
once every home copied, so a failed or interrupted run never leaves a half snapshot that a
restore could pick or a later run could link against, and `latest` stays where it was. The next
run **carries on** in that folder, and `--delete --delete-excluded` still makes the result exactly
what the home holds. Every delete (retention, a same-day rerun's old copy) happens after the
snapshot took its date. After a **successful** run, retention keeps the **14 newest snapshots plus
the newest of each of the 8 most recent older ISO weeks** — weeks that hold one, so nights the host
was down cost no depth — and deletes the rest. A failed run deletes nothing, and no run deletes the
snapshot it just wrote. rsync's exit 24 — a file that vanished between its listing and its copy,
routine on a live instance — still completes the snapshot; any other failure keeps none.

That includes a file the backup may not read: it runs as the host user, so one file a container
wrote as root with mode 0600 fails its home and the whole night with it. Every container that
writes a carried home therefore writes as the instance's uid (`RSCHED_UID`, 1000 by default), which
`tests/deploy/test_deploy_state.py` holds the compose file to. A `docker compose exec -u root` that writes
into a home brings the failure back. On a `Permission denied` in the backup's journal, list the
offenders with `find ~/<home> ! -readable`, then find out which writer made them before you chown
them.

A copy that fails, local or off-box, keeps **everything rsync printed** in
`<local root>/failed-copies/<day>-<tier>.log`: one entry per failed copy, the newest 30 files. The
journal shows the first lines of it under the failure and names the file, and the attempt's note in
`backup-attempts.jsonl` names it too. The reason is in those lines and not in rsync's closing one
(`some files/attrs were not transferred (see previous errors)`); they are kept whole because they
have no shape in common. `ERROR: <file> failed verification` and `skipping overly long name` carry
no `rsync:` prefix.
Symlinks are copied as links, but **not their times** (`--omit-link-times`), which SFTP cannot set.
`--one-file-system` keeps out a remote machine's share, mounted inside its routine's directory while
that routine runs.

Each home is copied with `--relative`, so rsync matches the exclude list against the same
HOME-relative names tar does: an exclude anchored to a workspace (`git-repos/<workspace>/apps`)
cuts the same files from both, which `tests/deploy/test_backup_snapshots.py` checks by running the two
side by side. An exclude takes effect the very next night, even for a file an older snapshot still
holds.

A `flock` keeps two runs from racing — a second one waits up to `LOCK_WAIT_S` (30 min) and then
FAILS, so `OnFailure=` pushes it. The root is created mode 700 because it carries `config.yaml`'s
bearer tokens and the Secrets store — check the mode the script reports, since a network share may
not honour it. `chrome-profile` carries the same torn-copy caveat as the tarball, and the script
says so on every run.

### Restoring

Restore with the service stopped, so nothing writes a home while it is copied back:

```bash
docker compose stop rsched          # host install: systemctl --user stop routine-scheduler
rsync -a --delete <local root>/snapshots/<YYYY-MM-DD>/routines/ ~/routines/
docker compose start rsched
```

A snapshot holds each home at its inventory path (`routines`, `conversations`,
`.config/routine-scheduler`, …); to restore `chrome-profile`, stop the `chrome` sidecar too.
`--delete` makes the home exactly what the snapshot holds, which also removes what no snapshot
carries — `.venv`s, `__pycache__`, a workspace's excluded bulk — each of which rebuilds on first
use or by its own setup. **Restoring from the OFF-BOX tier, leave `--delete` out**: it would erase
every run directory and cache that tier omits. One conversation or file is a plain `cp -a` out of
the snapshot; a whole host from nothing is `rsync -a <root>/latest/ ~/`, then step 3's
`docker compose up -d --build`.
**Never edit a file inside a snapshot**: an unchanged file is ONE file, shared by every snapshot
that holds it.

### Running it nightly

`deploy/rsched-backup.{service,timer}` are systemd **user** units — 03:30 with a 15-minute
jitter, and `Persistent=true` so a night the host was down runs once it is back.

**No time limit ends a backup run** (`TimeoutStartSec=infinity`): one would cut a copy that is slow
and still advancing. The script ends itself instead, in two ways.

- **A copy is limited by whether it still moves.** Each rsync of either tier runs with
  `--timeout=STALL_S` (3600 seconds; `deploy/backup.sh`): a copy across which nothing moved for that
  long, keep-alives included, ends with exit 30, and its attempt is recorded as failed with the
  words `ended as stalled`. A slow far end that is still working runs on.
- **Everything that is no copy gets `WEDGE_S` together** (7200 seconds; `deploy/backup/guard.sh`).
  Those steps have no progress to measure and take minutes on a healthy night. Past the budget the
  run is waiting on a target that stopped answering: its guard ends it, the attempt is recorded as
  `killed` with that reason, and the lock is free for the next night.

Either way the next run carries on in what was left. While a run lives its guard stamps
`~/routines/.control/backup-alive`, and the backup watch reads that heartbeat: an attempt with no
completion after it is stale as soon as its own row ends `failed`, `killed` or `refused`, or once
its run is gone without a row. How long an attempt has been running is never held against it.
**A host drop-in that sets `TimeoutStartSec` overrides the unit and brings the cut back**: keep none.
A run that is still going when the next night fires takes that night's place; the timer starts
nothing beside it.

Nothing in this repository installs them, deliberately: the backup root is host-specific, so write
[`deploy/backup.instance`](#where-the-backups-go) first. **Link them, never copy them**: a copied unit misses
every later change to the tracked one. A linked unit is the checkout's file, but systemd runs the
copy it LOADED until a `daemon-reload`, so `rsched-units-reload.path` watches `deploy/` and reloads
on every change there.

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

**A failed backup says so twice over, and the two paths fail independently.** The backup unit's
`OnFailure=` starts `rsched-backup-failed.service`, which POSTs one high-priority ntfy notification
naming the host and the `journalctl` command to read next. It takes `NTFY_URL` and `NTFY_TOPIC` from
`~/.config/routine-scheduler/secrets.env`, the store the `ntfy` util reads; with neither set it logs
that and exits 0. That half is systemd's deliberately: it works when the scheduler daemon is down,
which is exactly when a backup failure matters. Separately the daemon reads each tier's stamps and
files a `backup_stale` health event when the last COMPLETE snapshot is more than three days old — or
at once when an attempt (`.rsched-backup-started`) began after it and is older than the unit's time
limit (`src/rsched/daemon/watches/backup.py`) — which the console's blocked-work surface renders.

```bash
systemctl --user start rsched-backup-failed.service   # prove the push path once, on purpose
```

Needs `loginctl enable-linger <user>`, or the timer only runs while someone is logged in. Point it
elsewhere in `deploy/backup.instance`: a drop-in's `Environment=` loses to that file.

## 3. On the server

```bash
# prerequisites: Docker Engine + compose plugin, and internet (OpenRouter/Anthropic + the build).
scp ~/rsched-migration-*.tgz  <user>@<server>:~/               # from this machine

# on the server:
sudo useradd -m -u 1000 <user> 2>/dev/null || true             # match the bundle's uid (or set RSCHED_UID/GID)
mkdir -p /home/<user> && tar xzf ~/rsched-migration-*.tgz -C /home/<user>
cd /home/<user>/git-repos/routine-scheduler
grep -q '^RSCHED_HOME=' .env || echo 'RSCHED_HOME=/home/<user>' >> .env   # correct one that is there
grep '^RSCHED_CONTAINER_' .env                                 # keep both: routines name paths under the home
docker compose up -d --build                                   # builds the image, starts on :8321
```

Then browse to **http://<server>:8321** (token is in the migrated `config.yaml`). The
bundle carries `.env`, so this host starts on the source host's compose selection:
`deploy/nat64.sh status` shows it. The engine pushes every commit it makes to the repository's origin with
`deploy/post-commit`; nothing is installed in a repository. Where the line has IPv4 of its own, `deploy/nat64.sh off`
drops NAT64.

Transferring the image instead of building on the server (offline server):
```bash
# on this machine:  docker save rsched:latest | gzip | ssh <user>@<server> 'gunzip | docker load'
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
- **restart:** `restart: unless-stopped` + `stop_grace_period: 20s` match the host unit's
  `Restart=always` / `TimeoutStopSec=20`. A drain-and-exit restart just exits 0 and Docker
  relaunches it.
- **health:** compose probes the console every 30 s and reports `healthy` / `unhealthy` — a
  report, never a restart ([Health](#health)). systemd had no equivalent.

## One compose selection per host

Which files make up the project and which profiles are on belong to the HOST, so they live in the
one place Compose reads on every command run from the checkout's root — `.env` — and never in a
command's flags:

| Line in `.env` | Written by | Present while |
| --- | --- | --- |
| `COMPOSE_PROFILES=machine` | you, once, when the machine is set up ([The machine](#the-machine)); several profiles are joined by commas | the host runs `machine` |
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
next `docker compose up -d` recreates it. `tests/deploy/test_deploy_selection.py` drives nat64.sh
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
  THROWAWAY browser. The utils that need a **logged-in** one (`browser-session`, and
  `job` for signed-in job boards) are served by the `chrome` sidecar instead, at
  `http://172.30.7.10:9222` — see [docs/browser-sessions.md](../docs/browser-sessions.md). Its
  profile is a bind mount and part of the migration bundle, but the sessions inside it are not
  portable off a desktop machine: signing in is a one-time human step per host.
- **Dependency changes** committed by self-audit or scheduler-builder are picked up on the next restart: the
  entrypoint syncs `/opt/rsched-venv` to the mounted `uv.lock` before it starts the daemon. It does so
  as the user `rsched-venv`, which owns that environment, so a run cannot change the
  packages the daemon imports. The checkout must be readable to that user, a member of the run user's group.
  Jailed utils and scripts build their environments in a cache of their own, `~/.cache/rsched-uv`.
- **A line without IPv4 needs the NAT64 override.** `deploy/nat64.sh on` writes the
  `COMPOSE_FILE` line into `.env` with `compose.nat64.yml` last
  ([one compose selection per host](#one-compose-selection-per-host)) and runs
  `docker compose up -d`, which recreates `rsched` and `chrome` with its public DNS64 resolvers:
  IPv4-only hosts (GitHub) are reached through a translating gateway while dual-stack hosts still
  go direct. The model gateway is another repository's stack and is not touched. Every later
  compose command reads the same line, so a rebuild keeps the resolvers. The script refuses,
  changing nothing, while a service that has a container here is outside the selection — on a
  host running the machine, while `.env` lacks `machine` in `COMPOSE_PROFILES`.
  `deploy/nat64.sh status` shows the selection and each
  container's resolvers. Turn it `off` the day IPv4 returns: a third party's gateway then sees
  the destination of every IPv4-only call for no benefit.
- **Host mounts (`/mnt`, `/srv`, `/tmp`) are bind-mounted with `rslave` propagation** so the
  fs-roots picker can offer USB disks / NAS mounts, including ones mounted on the host AFTER the
  container started; without the bind the picker shows an explained empty state. Takes effect on the next
  `docker compose up -d`; drop a volume line if the host has no such directory.
- **What only one host has stays out of the committed `docker-compose.yml`.** Its project workspaces
  ([Project workspaces](#project-workspaces)), its extra paths and its resource ceilings go in a
  `docker-compose.override.yml`, which is gitignored, so an update never clobbers them. Compose
  merges it by itself only while nothing names the file list. nat64.sh's list names it; a list typed
  by hand does not. Create or delete the override while NAT64 is on, then run `deploy/nat64.sh on`
  again, so the list follows. A path must ALSO be granted to the routine as an fs-root (the routine's Filesystem roots) before a run
  may read it; a bind mount alone makes it visible to the container, not to the sandboxed run.

## The image

Every image is built here — `Dockerfile` (the engine), `deploy/Dockerfile.chrome`,
`deploy/Dockerfile.tor` and `deploy/Dockerfile.machine` (from the
engine's image, which compose builds first) — and none is pulled as is. **Every image
any of them reads is pinned by digest, its tag kept beside it** (the full digests live in the
files):

| Pin | What it is | Used for |
| --- | --- | --- |
| `python:3.12-slim-trixie@sha256:5b5fe805…` | Python 3.12.16 on Debian 13 | the engine's base |
| `node:24-trixie-slim@sha256:83079001…` | Node 24.23.0, npm 11.21.3 | the engine copies `node`, npm, npx, corepack and the headers out of it |
| `ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0…` | uv 0.13.15 | the engine copies `uv` and `uvx` out of it |
| `debian:trixie-slim@sha256:a29215f6…` | Debian 13 | the `chrome` and `tor` bases, and the stage that makes the machine's disk image |

A tag moves — it is pushed again for every Debian point release and Python patch — so without a
digest two builds of one commit could differ with nothing in the repository to say why. Docker reads
only the digest when both are given; the tag records what it was resolved from. Each
digest is the image INDEX, which covers every platform, so the same line still builds on amd64
and arm64. The two images the engine only copies from are build stages of their own, so they are
pinned on FROM lines like the base, and `tests/deploy/test_deploy_image.py` holds every FROM, every
`COPY --from` (a stage name, never an image) and any image compose would pull to that shape.

The `claude` CLI is pinned by version (`CLAUDE_CODE_VERSION` in the `Dockerfile`), and so is the
hypervisor. Deliberately NOT pinned: the apt packages (installed from the live Debian mirror at
build time, so they carry that day's security fixes) and Google Chrome (the stable channel — the
sites the browser utils read score its version).

The price of a pinned base is that it no longer picks up Debian or Python security rebuilds by
itself. Bump on a schedule — monthly is plenty — and whenever a CVE in the base matters.

### Node 24 LTS

Copied out of the official `node` image rather than installed from a third-party apt repository: the
binary is the nodejs.org release build, whose GPG-signed checksum that image verified, and the digest
pins those bytes. It lives at `/usr/local/bin/node`. What runs on it:

- **the `claude` CLI's install.** `@anthropic-ai/claude-code` is a native binary placed by the
  package's npm postinstall, and the package declares `engines.node >=22`. The postinstall is allowed
  by name, and the build runs `claude --version`, so a postinstall that silently left the package's
  stub in place fails the build instead of the `claude` util's first call.
- **`node --check`,** the JS syntax gate of library utils: `code-search` (`sym check`, which
  self-audit runs over the console's ES modules) and `html js-check` (inline scripts).
- **what runs start themselves:** a routine's own JS test harnesses, and npm builds.

Not Playwright: its Python wheel carries its own Node driver. Node 24 is maintained until April
2028; moving to the next LTS is a decision, made in the Dockerfile's tag and `NODE_MAJOR` in
`tests/deploy/test_deploy_image.py` together.

### Local time

Compose mounts the host's `/etc/localtime` (its zone's rules) and `/etc/timezone` (its name) into the
engine, `uitest`, `chrome` and `machine`, so logs, `date` and schedules follow the host. Docker
resolves a symlink at a mount's destination, and in the Debian base images `/etc/localtime` is one, to
`/usr/share/zoneinfo/Etc/UTC`. Mounted through it, the host's zone replaces the zone database's UTC
entry: `ZoneInfo("UTC")`, `TZ=UTC date` and a schedule in `UTC` all give the host's local time, and
nothing raises an error. So each of the three Dockerfiles replaces the symlink with a regular file
after its last `apt-get`, and `tests/deploy/test_container_local_time.py` holds them to it.

**An install whose images were built without that step owes one [rebuild](#rebuilding)**: `docker
compose build`, then `docker compose up -d` to recreate the containers. A code update or a restart
changes nothing, because the mount is made when a container is created. The engine says which it is:
the `zone-database` line of `rsched postdeploy`, which the daemon also runs at every start, filing a
failure as a health event. The other containers are checked by hand, each line ending in `+0000` (July,
because a host on British time agrees with UTC in winter):

```bash
for c in rsched rsched-uitest rsched-chrome rsched-machine; do   # leave out one this host does not run
  docker exec -e TZ=UTC "$c" date -d 2026-07-15 "+$c %z"
done
docker exec rsched date +%z                                      # the host's own offset
```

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
with `.python-version` (`tests/policy/test_python_pin.py` holds the two together), Node with `NODE_MAJOR`,
Debian (`trixie` → its successor) in every Dockerfile that names it.

### Rebuilding

```bash
cd ~/git-repos/routine-scheduler
deploy/nat64.sh status                      # the selection both commands read; what runs now
docker compose build                        # every image the selection names
docker compose exec -u 1000 rsched /opt/rsched-venv/bin/rsched drain   # pause scheduling, wait for in-flight runs
docker compose up -d                        # recreates each container whose image or config changed
docker compose exec -u 1000 rsched /opt/rsched-venv/bin/rsched drain --resume   # lift the pause the drain left in place
docker compose exec -u 1000 rsched /opt/rsched-venv/bin/rsched postdeploy   # the live instance, checked + recorded (below)
```

Both run bare, from the checkout's root: they read this host's files and profiles from `.env`
([one compose selection per host](#one-compose-selection-per-host)), so the rebuilt fleet keeps
the override's memory ceilings, the NAT64 resolvers while they are on, and `machine` on a host
that runs it. A file
flag or a profile flag here would replace that selection for the one command.

The CLI is named by its full path because the image does not put `/opt/rsched-venv/bin` on
`PATH`: a bare `rsched` inside `docker compose exec` is not found. `-u 1000` keeps what it
writes owned by the instance's uid.

For a NEW IMAGE, `up -d` replaces the running `rsched` process — unlike a code change, which it
never reloads (CLAUDE.md, "Deploy") — and any routine running at that moment goes with it. That
is what `rsched drain` above is for: it pauses scheduling and waits for the in-flight runs, so
the recreate interrupts nothing, and it exits non-zero naming what is still running (chain it
with `&&` and the deploy stops instead of eating a run). Restarting WITHOUT draining is survivable
but not free: the run is re-opened at the next boot and any child run it had in flight is lost.
A tool of the host that needs the scheduler quiet for its own work uses the same two commands with
`--holder <its name>`, and never imports the package (docs/contracts.md, Restarting).
The browser's profile and tor's state survive the recreate (a bind mount and a named volume). Then:

```bash
docker inspect --format '{{.State.Health.Status}}' rsched   # starting, then healthy (below)
docker compose exec -u 1000 rsched node --version           # v24.x
docker compose exec -u 1000 rsched claude --version         # the CLI answers
docker compose exec -u 1000 rsched uv --version             # uv 0.13.15
docker compose exec -u 1000 rsched gh --version             # its apt repository was read
```

`-u 1000` is the runtime user: an `exec` as root leaves root-owned files in that user's caches
([When the console goes slow](#when-the-console-goes-slow)).

### After the deploy — verify the LIVE INSTANCE

Everything above this line verifies a BUILD ARTEFACT: the image answers, node is v24, the CLI is
installed. None of it says the instance now serving is healthy, or that what it serves is what you
built. That is one command, and it is read-only against the box:

```bash
docker compose exec -u 1000 rsched /opt/rsched-venv/bin/rsched postdeploy   # host install: uv run rsched postdeploy
```

One line per check, then a summary. **Exit 1 means act before you walk away**; a NOTE is
information and keeps the exit code green, so this is safe to chain after the deploy.

| Check | Reads | A FAIL means |
| --- | --- | --- |
| `served-identity` | `/api/status` at `--url` (default `http://127.0.0.1:<config port>`) | nothing answered, and the line says which kind of nothing: refused (wrong host, or the container is down), a timeout (up but busy — asked again every 5 s for up to a minute first, since a just-restarted daemon is swamped by reconnecting console tabs), a refused token, a server error, a mistyped url. Nothing below it is a verdict then. **The address and where it came from are printed with every run**, so a session is never about the wrong machine unnoticed |
| `build-skew` | the version `/api/status` serves vs `__version__` in the checkout, plus the daemon's own `build_skew` | the deploy did NOT relaunch the process. `docker compose up -d` compares the CONFIG, finds no drift because the source is bind-mounted, and no-ops — a green `compose config` and `Container rsched Running` both look like success |
| `zone-database` | what `UTC` and `Etc/UTC` are off by in January and in July, in the container the command runs in | the host's local time is mounted over the zone database's UTC entry, because the container runs an image built without the step under [Local time](#local-time). Rebuild and recreate |
| `scheduler-code` | whether the scheduler's Python, packages, source or uv cache lie in a folder every jail may write, and whether an installed package file is a hard link | a run could change code that runs outside the jail. For hard links, on a host install made before the scheduler kept its own copies: `uv sync --reinstall` in the checkout ([docs/sandboxing.md](../docs/sandboxing.md)) |
| `backup-freshness` | `.rsched-backup-completed` under each tier's folder in `deploy/backup.instance`, via `readmodels/backup_state.staleness` | no COMPLETE snapshot inside the window, or an attempt since then that did not complete — **or no readable record at all, or a tier with no target configured**, which is equally a FAIL here |
| `state-path-ownership` | every home the daemon writes (`routines`, `conversations`, `background`, the library, `.config/routine-scheduler`) and the files under them | a path is owned by a uid the daemon cannot write as. One root-owned 0600 file fails its whole home for `backup.sh`, which reads every home as the host user — and a failed home keeps **no snapshot that night** |
| `model-chain-depth` | every routine's model roles and the server's own pointers, via `rolechecks.chain_problems` | never a FAIL: a NOTE counts the roles with no fallback outside their own failure domain, or says the model catalog could not be read |

The reference uid is **whoever owns `routines_home`**, never `id -u`: an `exec` without `-u 1000`
runs as root, and then every root-owned file would compare equal and the check would pass on
exactly the instance it exists to catch.

Each session appends one row to `~/routines/.control/postdeploy.jsonl` — timestamp, URL, version,
build, a verdict per check, and the summary line — so "when did this last look clean" is a
question with an answer:

```bash
tail -n 3 ~/routines/.control/postdeploy.jsonl | python3 -m json.tool
```

`--no-record` prints the checklist and writes nothing. `--url` points it at another instance (the
address is printed with the verdicts). The command never restarts and never fixes anything: each of
these defects needs a different fix, so the verdict is yours.

## Health

The `rsched` service carries a compose healthcheck: every 30 s, `curl` inside the container asks
for `http://127.0.0.1:8321/manifest.webmanifest`. That route is the app's own and takes no token
by design — a browser fetches a manifest without credentials — so no credential is stored in the
compose file or the image to probe it. It lives in compose, beside the restart policy, so a retune
is a `docker compose up -d`, not a rebuild. The states:

- **`starting`** — no probe has answered yet. The port opens only at the END of a boot (the entrypoint's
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
  START after one try (a vanished bind source, usually): `docker ps -a`, then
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
`secure` flag on the browser-screen cookie (`web/screens/relay.py`), because behind a
proxy the request it sees is plain `http`.

**An example.** `https://rsched.example.org` is a CNAME to the router's DDNS name, served by a Caddy
container that owns ports 80/443 (Let's Encrypt) and proxies to `<server>:8321`. It answers the home
network and VPN only — any other source gets a 404. Where a LAN or VPN client reaches it through the
router's hairpin NAT, its source is rewritten to the WAN IP, so the allow-list is the LAN's range plus
the WAN IP, and a timer has to rewrite that IP when the DDNS name moves. Caddy's `private_ranges` is
no substitute: docker's userland proxy hands requests over from a 172.x bridge address.

## The browser test container

The browser suite (`-m ui`, and the release gate's browser stage) runs in the `uitest` service,
never in the engine container. It launches a Chromium per xdist worker; beside the daemon, one
memory cgroup would hold both, and the kernel's OOM killer could take the DAEMON, whose death ends
the container and orphans every live run. In `uitest` a suite that runs out of memory loses a test
worker and its gate says so.

It is the engine image (`rsched:latest`, built by the `rsched` service — so build that first)
with one process, `deploy/uitest/runner.py`, which runs the jobs the gate drops into
`<checkout>/.uitest-jobs` from inside the engine container. It mounts the checkout and a
read-only browser cache, nothing else. Give it its own ceiling in the host's
`docker-compose.override.yml`, sized for the suite's four browser workers (`tests/support/browsersource.py`
`BROWSER_WORKERS`). Raise the worker count only with a full-suite peak measured inside this cgroup,
and the ceiling only on a host with the memory to spare. The container's cap does not protect the
HOST: a gate started while the host is short can still drive a global OOM, so every test session
waits until `MemAvailable` covers it (`tests/support/memgate.py`).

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
so the number bounds the job from below). **In this service it is always `lower`**: the container
mounts `/sys/fs/cgroup` read-only, so the mark cannot be reset and covers the container's whole life
rather than one job. A sampled reading carries that mark too, as `cgroup_lifetime_peak_bytes` /
`lifetime_pct_of_limit` — an upper bound beside the lower one. `upper` is a mark that could be
attributed to nothing (a second job in the same cgroup with no `memory.current` to poll). No line at
all means not measured: an older runner, or a cgroup it could not read — never zero.

It can say "this stage peaked at N GB of its M GB ceiling". It can NEVER say "no OOM occurred":
a restart starts a fresh cgroup, and the kill leaves nothing in these files. That question is
the host's alone — `journalctl -k | grep 'Memory cgroup out of memory'`. Set `mem_limit` from a
week of these peaks, not from one run.

## The machine

Opt-in per host (`docs/machine.md` says what it is). Routines set to run in the machine share ONE
virtual machine, each as a Linux user of its own; it runs while one of them needs it and is suspended to disk otherwise. The host needs
hardware virtualisation (`ls -l /dev/kvm`), memory for the machine and what surrounds it, about 20 GB
of disk for the image and the running system, and a Docker Compose that can build one service's image
from another's (`additional_contexts` with `service:`).

Its container mounts each user's folders, which Docker's default AppArmor profile forbids, so it has a
profile of its own. **Load it on the host first, and again after a change to the file**: Docker refuses
to start the container without it, and the container refuses to run under another.

```bash
cd ~/git-repos/routine-scheduler
sudo install -m 0644 deploy/machine/apparmor/rsched-machine /etc/apparmor.d/
sudo apparmor_parser -r /etc/apparmor.d/rsched-machine
# add `machine` to the host's profile list (keep whatever is there)
if grep -q '^COMPOSE_PROFILES=' .env; then sed -i 's/^COMPOSE_PROFILES=\(.*\)$/COMPOSE_PROFILES=\1,machine/' .env
else echo 'COMPOSE_PROFILES=machine' >> .env; fi
docker compose build machine          # the engine's image first, then the guest's system and its disk
docker compose up -d
docker logs rsched-machine | tail
```

Then set `machine_view_url` in **Settings → Server** to `http://172.30.7.21:6080/vnc.html`, so the console can
show its screens. The door in front of them checks the broker's own key, which the console reads itself; there
is no token to put anywhere.

| Line in `.env` | Default | What it sets |
| --- | --- | --- |
| `RSCHED_MACHINE_MEM_LIMIT` | `6g` | the container's ceiling. Keep it 2 GB above the machine's memory, which is a setting of the console: above it the kernel ends the machine |
| `RSCHED_MACHINE_CPUS` | `2` | the machine's processors |
| `RSCHED_MACHINE_HOME_GB` | `16` | the most one user's home disk may grow to |
| `RSCHED_MACHINE_ROOT_GB` | `12` | the running system's disk, made new at every clean boot. Never below the image's own size |

A rebuilt image reaches the machine at its next clean boot, which the broker makes instead of resuming
a machine that was suspended under another image.

### From the desktop container

<!-- MIGRATION(expires=2027-02-01): this section goes with `rsched/config/machine_migration.py`. -->
An instance that ran the `desktop` service, which gave every routine a virtual machine of its own, owes these
steps once, **before the first `docker compose` command on the new checkout**. A routine that had a desktop keeps
its permission and its home; where its commands run does not change.

`deploy/machine/migrate-from-desktop.sh` does all of them, in order. It says what it would do and
changes nothing until `--apply`, each step is skipped when it is already done — so a second run after
a failure is safe — and it copies `.env` and `docker-compose.override.yml` beside themselves before
it edits either. It stops rather than guessing: no `/dev/kvm`, no `apparmor_parser`, too little disk,
or an override file it cannot rewrite safely, and it exits having changed nothing. It pauses scheduling
and waits for the runs in flight first, and resumes scheduling once the new containers answer.

```bash
cd ~/git-repos/routine-scheduler
./deploy/machine/migrate-from-desktop.sh            # what would happen
./deploy/machine/migrate-from-desktop.sh --apply    # do it
```

What it does, should you prefer to do it by hand:

```bash
cd ~/git-repos/routine-scheduler
docker stop -t 45 rsched-desktop && docker rm rsched-desktop      # closes every home disk cleanly
# the home disks: the machine takes them over under the same names, and hands each to its user
data="$(sed -n 's/^RSCHED_HOME=//p' .env)"; data="${data:-$HOME}"
mkdir -p "$data/machine/homes" && chmod 700 "$data/machine" "$data/machine/homes"
mv -n "$data"/desktop-vm/homes/{routines,conversations}--*.img "$data/machine/homes/"
# .env: the profile's new name, and the lines nothing reads any more
sed -i -e '/^COMPOSE_PROFILES=/s/\bdesktop\b/machine/' -e '/^\(RSCHED_\)\?DESKTOP_/d' .env
```

- In `docker-compose.override.yml`, delete the `desktop:` block: with no such service left, compose refuses
  the whole file. A workspace it mounted belongs under `machine:` now ([Project workspaces](#project-workspaces)).
  Delete what the override gave `rsched` for virtual machines too (`/dev/kvm`, `/dev/net/tun`, `NET_ADMIN`): the
  engine starts none.
- Load the AppArmor profile, then build and start as above; `.env` already names the profile. The engine's
  image changed as well.
- The daemon's next start moves its own settings: it renames the screens' address in `config.yaml`, drops the keys
  nothing reads, takes the old token's grant from every `routine.yaml`, and gives the live library the released
  `desktop` util and `desktop-sessions` permission text.
- Delete the two desktop tokens in **Settings → Secrets**. Once every routine found its files,
  delete `desktop-vm` and the image `rsched-desktop:latest`.

## When the console goes slow

Measure before guessing. Every read model on this instance answers in well under a second in
isolation, so a request over two seconds is queueing or contention, and the daemon records
both halves of that:

```bash
TOKEN=$(grep -oP '^token:\s*"?\K[^"]+' ~/.config/routine-scheduler/config.yaml)   # quoted or not
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8321/api/debug/slow      # the last 50 slow requests
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8321/api/debug/threads   # every thread's stack, in-flight count, threadpool tokens
docker logs rsched --since 1h 2>&1 | grep "slow request"
```

Both debug routes take the operator's primary token only. For a native sample of the whole
process (C frames included), the container carries `SYS_PTRACE` for exactly this. It runs as
root, which ptrace needs — so with root's OWN uv cache, which leaves no root-owned files in the run user's
home. The image has no `pgrep`; the daemon is the process started from the console script:

```bash
docker exec -e HOME=/root rsched sh -c 'uvx py-spy dump --pid $(grep -lzx "/opt/rsched-venv/bin/rsche[d]" /proc/[0-9]*/cmdline | head -1 | cut -d/ -f3)'
```

