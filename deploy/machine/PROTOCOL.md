# The machine's protocol

The contract between the four parts of the one virtual machine: the **callers** (engine, daemon,
command client, console relay), the **broker** (`deploy/machine/broker/`, in the `machine`
container), its **root helper** (same container) and the guest's root **supervisor**
(`deploy/machine/guest/`). Protocol version: **1**. A change to anything here changes both sides
in one commit.

## Common to every connection

- Unix stream sockets (the guest is reached over vsock, which the hypervisor presents as one).
- One JSON object per line, UTF-8, `\n` terminated, at most 8 MiB. Binary data is base64.
- One request per connection. Unknown fields are refused (`bad_request`), never ignored.
- A refusal is `{"error": {"code": str, "message": str, "effects": "none"|"unknown"}}` and then the
  connection closes. `message` is written for a person.

| `code` | Meaning | Worth trying again |
|---|---|---|
| `unauthorised` | the key is missing or wrong | no |
| `bad_request` | the request does not have the shape below | no |
| `refused` | understood and not done; the message names the folder, setting or user | after that is changed |
| `busy` | something else is in the way; the message names it | later |
| `unavailable` | the machine could not be started for this request | once |
| `failed` | the machine failed twice; the operator must act (`power_off`) | after that |
| `lost` | the machine ended while this was open | see `effects` |

`effects: "unknown"` means the command may have done any part of its work. It is **never** rerun by
anyone without a person or the model deciding so. A command whose request reached the guest and whose
answer did not come back is `unknown` too, although no `started` was seen; so is one that the
supervisor answers with an error after its `started`.

## Files

`CONTROL` = `$MACHINE_CONTROL`, default `~/.local/share/rsched-vm/machine` (mounted into the engine
and the machine container, mode 0700). `STATE` = `$MACHINE_STATE`, default `~/machine` (the machine
container only).

| File | Written by | Content |
|---|---|---|
| `CONTROL/key` | broker, once, 0600 | 64 hex characters and a newline. It authorises every caller, so it is protected like the secret store: no jail mounts it, the guest never sees it |
| `CONTROL/broker.sock` | broker, 0600 | the socket callers connect to |
| `CONTROL/settings.json` | the daemon, atomically, from `config.yaml` | the machine's settings, below |
| `STATE/users.json` | broker, atomically, 0600 | the users, below |
| `STATE/homes/<home>--<slug>.img` | broker, 0600 | one user's home disk (ext4, label `machine-home`) |
| `STATE/vm/` | broker | the running or suspended system: `root.qcow2`, `serial.log`, `vmm.log` |
| `STATE/snapshot/` | broker, 0700, files 0600 | the hypervisor's snapshot and `READY.json`. Never backed up |
| `STATE/run/screens/<token>` | broker | one Unix socket per open screen; raw RFB |

`settings.json` — all fields required; a missing or invalid file closes the commands' link, and new
leases are refused with the reason:

```json
{"version": 1, "memory_mb": 4096, "idle_suspend_min": 5, "max_screens": 3, "fresh_boot_h": 24,
 "network": {"mode": "allow", "entries": ["192.0.2.10", "198.51.100.0/24", "gateway.example.org"]}}
```

`network` is what **commands** may reach. `allow`: only what is listed. `block`: everything except
what is listed. An entry is an address, a CIDR range or a host name, in canonical spelling.
`network: null` says that the operator's rule cannot be read: treated like a missing file, and so is
a `block` rule naming a host about which no name server has given an answer since the rule was read. The
screens' link is not configurable: the internet, never a private address. The broker reads the file
at every lease and every few seconds. A new `memory_mb` takes effect with the next clean boot,
which it causes at the next start.

`users.json`:

```json
{"version": 1, "next_uid": 20002,
 "users": {"routines/alpha": {"uid": 20000, "created": 1767225600.0}}}
```

`next_uid` only grows: a uid is never given twice, also after its user was deleted.

`READY.json` — the snapshot's one-use marker, written last, removed **before** a restore starts:

```json
{"version": 1, "image": "<content of /opt/machine/image-id>", "memory_mb": 4096, "cpus": 2,
 "booted_at": 1767225600.0, "saved_at": 1767229200.0}
```

A snapshot without a marker, of another image, of another size, or older than `fresh_boot_h`
counted from `booted_at` is deleted and the machine boots clean.

## Callers → broker (`CONTROL/broker.sock`)

A caller first sends the content of `CONTROL/key`, 64 characters and a newline, then its request:
`{"op": str, "protocol": 1, …}`. It may send both at once. Every jailed command has the operator's
uid and may connect to the socket, so the broker reads one short line of a connection until it has
seen the key, and keeps at most 64 connections that have not shown it: one more ends the oldest.

`USER` is `{"home": "routines"|"conversations"|"background", "slug": str}`: the ROOT run's home and
directory name. A background task names its owner. Only the engine side composes it.

`TREE` is the list of host folders and files the user may see, by the same absolute path:
`[{"path": str, "mode": "list"|"ro"|"rw", "optional": bool}]` (`optional` defaults to false).

- `list`: a directory that shows only the entries named beneath it. Nothing can be created in it.
- `ro` / `rw`: this folder with everything in it, or this one file.
- The routine's own directory is `list`; its sealed children are `ro`, its unsealed ones `rw`, and a
  withheld child is simply not named. A top-level file is named as a file.
- A path that does not exist is refused by name, or skipped when `optional`.
- Refused by name: a path outside `$MACHINE_SHARE_ROOTS`, a path that is or goes through a symbolic
  link, anything in `CONTROL` or `STATE` and any folder shown whole that holds them, and `rw` on a
  `routine.yaml`, on a routine's root or on a folder above one.
- An entry beneath a folder that is itself `ro` or `rw` holds only until a process on the host
  replaces or deletes it there; the user's next lease or command puts it back. A seal that must
  always hold is therefore named beneath a `list`, as in a routine's own directory.
- A user has one tree, the union of what its open leases name; `rw` wins over `ro`, and either over
  `list`. A lease's folders leave with it.
- File locks are **not** shared between the host and the machine: a file or SQLite database that a
  command there and a process on the host write at the same time is not protected by its lock.
- The engine's environment, its package and the util library are in every tree, read-only
  (`$MACHINE_SYSTEM_SHARES`); no caller names them.

**The machine is needed while at least one `run`, `call` or `viewer` connection is open.** The
kernel closes a connection when its holder dies, so nothing has to be cleaned up by a caller.

While a request waits for the machine, the broker sends `{"waiting": str}`: when the reason changes,
and at least every 30 s until its answer, however long that takes. None comes after the answer. A
caller that hears nothing for 180 s may take the broker for gone.

### `run` — a run's lease

`{"op": "run", "user": USER, "run_id": str, "screen": bool, "tree": TREE}`
→ `{"ok": true, "lease": str, "uid": int, "screen_error": str}`

Held from before the first turn until after the outcome script; closed while the run waits for a
person or is paused. The user is logged in with its first lease and logged off with its last: every
process ended, the screen closed, the home detached. `screen_error` is `""`, or why the screen this
run asked for is not open; a later `call` with `screen` tries again.

A screen is in use while a viewer, a command that drives it or the run it was opened for is there. One
screen more than `max_screens` closes the one unused for longest, and is refused as `busy`, naming the
users, when all are in use.

Closing it ends every call opened under it. A new `run` with the same user is answered only once
those are gone; one with the same `run_id` ends the older lease itself (`why: "superseded"`), so a
resumed run never meets its predecessor's commands. If the broker ends it, it sends
`{"event": "ended", "why": "lost"|"power_off"|"stopping"|"superseded", "message": str}` and closes.

### `call` — one command

`{"op": "call", "user": USER, "lease": str|null, "argv": [str], "cwd": str, "env": {str: str},
"spec": SPEC, "screen": bool, "tree": TREE}`

`lease` is the run's lease, null for a command outside any run (a gate). A lease that is no longer
open is refused. `spec` is the Landlock spec of `src/rsched/sandbox/landlock.py`, applied in the
guest whatever `sandbox:` says. `env` is the command's whole environment. `screen` says that the
command drives the user's screen, which is then opened first. There is no standard input.

The broker answers with frames, in the order the command produced them within one stream:

- `{"started": true}` — the command runs
- `{"stdout": base64}` / `{"stderr": base64}` — at most 64 KiB each before encoding
- `{"blocked": [str]}` — what the operator's network rule kept this user from reaching while the
  command ran, in words: `203.0.113.9 (tcp 443)`, or a host name that was not looked up. Directly
  before `exit`, and only when there is something. The user's commands share one address, so one that
  ran at the same time may have been the one that tried
- `{"exit": {"code": int|null, "signal": int|null}}` — last; exactly one of the two is not null

The caller may send `{"signal": "TERM"}` once. The broker passes it on and sends `KILL` 30 s later.
Closing the connection kills the command at once. A client that is asked to stop therefore sends
`TERM`, keeps relaying, and exits with what `exit` says.

### `viewer` — the operator opens a screen

`{"op": "viewer", "user": USER}` → `{"ok": true, "lease": str, "uid": int, "token": str}`

`token` names the socket `STATE/run/screens/<token>`; websockify serves that directory with
`--token-plugin UnixDomainSocketDirectory`. It is new for every screen that is opened. The screen
stays while the connection is open; a preview opens no lease. Outside a run this is a session of its
own: logged in here, logged off when it closes. It ends like `run`, and also with
`why: "screen_ended"`.

### Operator's requests

- `{"op": "state"}` → the object below. Never starts the machine.
- `{"op": "end_screen", "user": USER}` → `{"ok": true, "ended": bool}`. One user's screen only.
- `{"op": "power_off"}` → `{"ok": true}` when it is off. Open leases end (`why: "power_off"`), open
  calls answer `lost`. It also leaves `failed`, and discards a snapshot. The caller names everyone
  in `needed_by` to the operator first.
- `{"op": "forget_user", "user": USER}` → `{"ok": true, "forgotten": bool}`. Deletes the home disk;
  the uid is not used again. `busy` while the user is logged in.

```json
{"state": "running", "since": 1767225600.0, "booted_at": 1767225600.0, "idle_since": null,
 "memory_mb": 4096, "needed_by": [{"kind": "run", "user": "routines/alpha", "run_id": "r1",
                                   "since": 1767225600.0, "waiting": false}],
 "users": [{"user": "routines/alpha", "uid": 20000, "logged_in": true,
            "folders": [{"path": "/home/operator/routines/alpha", "mode": "list"}],
            "screen": {"token": "…", "since": 1767225600.0, "in_use": true}}],
 "last_suspend": {"at": 1767225600.0, "seconds": 4.3}, "last_error": "",
 "settings_error": "",
 "network": {"applied": true, "mode": "allow", "entries": 3, "unresolved": ["old.example.org"],
             "without_effect": [], "error": "", "blocked_error": "",
             "blocked": [{"user": "routines/alpha", "to": "203.0.113.9", "port": "tcp 443",
                          "at": 1767225600.0}]}}
```

`blocked` is what the rule kept from whom in the last 24 hours, the newest first and at most 200;
`port` is empty for a host name that was not looked up. `blocked_error` says why it cannot be read.
A broker that starts begins with none.

`unresolved` are host names with no address right now; `without_effect` are IPv6 entries, because
the guest has no IPv6 at all. `last_suspend` is null before the first.

**States:** `off, starting, running, suspending, suspended, failed`. A caller that gets no answer
says `unknown`, which the broker never sends.

## Broker → supervisor (vsock port 7000)

The hypervisor presents the guest's vsock as `STATE/run/vsock.sock`. The broker connects, sends
`CONNECT 7000\n`, reads `OK <number>\n`, then speaks this protocol. The supervisor serves
connections in parallel. Every request is answered `{"ok": true, …}` or
`{"error": {"code": "refused", "message": str}}`. The guest never opens a connection to the host.

The broker waits 5 s for the answer to `hello`, 30 s to `mount_tree` and `unmount_tree`, 90 s to
`login`, `update_tree`, `end_user`, `logoff`, `start_screen` and `stop_screen`, 20 s to anything
else; the frames of `run` have no limit. A supervisor that has not answered by then counts as gone,
and the machine with everybody in it as lost: it therefore refuses in time what one user's processes
hold up.

| Request | What it does |
|---|---|
| `{"op": "hello"}` | → `{"ok": true, "protocol": 1}`. Answered only when users can be logged in |
| `{"op": "set_clock", "time": float}` | sets the system clock (seconds since 1970). After every resume, before anything else |
| `{"op": "login", "uid": int, "user": str, "home": str, "disk": str, "commands": str, "screens": str}` | the user's two networks, with these addresses, one on each link; account `u<uid>`, group the same number; waits up to 10 s for `/dev/disk/by-id/virtio-<disk>`, mounts it in the user's own mount namespace at `home`, and gives the home to `uid` when its root belongs to another |
| `{"op": "mount_tree", "uid": int, "tag": str, "paths": [str]}` | mounts the virtio-fs device `tag` (waits up to 10 s for it) and binds each of `paths`, which exist in it as `<root>/<path>`, at the same absolute path in the user's namespace |
| `{"op": "update_tree", "uid": int, "paths": [str]}` | the new complete list: binds what is new, lazily unmounts what is gone |
| `{"op": "end_user", "uid": int}` | ends every process of the user, its screen included; TERM, KILL after 5 s. Answers when none is left |
| `{"op": "unmount_tree", "uid": int}` | unmounts the paths and the device. An error when it is still busy, never a lazy unmount |
| `{"op": "logoff", "uid": int}` | unmounts the home and removes the account |
| `{"op": "start_screen", "uid": int}` | → `{"ok": true, "started": bool}`: starts the user's session and answers when its display accepts connections; `false` when one is open already. A session may end by itself, so the broker asks before every use of the screen |
| `{"op": "stop_screen", "uid": int}` | ends the session's processes only |
| `{"op": "connect_screen", "uid": int}` | → `{"ok": true}\n`, then this connection carries raw RFB both ways |
| `{"op": "run", "uid": int, "argv", "cwd", "env", "spec"}` | the command, as in `call`, as that user in a cgroup of its own, under `landlock.py SPEC -- CMD`. The same frames come back. `{"signal": "TERM"\|"KILL"}` goes to the whole group. When the connection closes, the group is killed |

Order at a log-in: disk attached, `login`, tree staged, file daemon started, device attached,
`mount_tree`, `start_screen`. Order at a log-off, which must hold because a guest that is suspended
with a folder attached never gets it back: `end_user`, `unmount_tree`, device removed, file daemon
stopped, `logoff`, disk removed.

Adding a folder: staged on the host, then `update_tree`. Taking one away: `update_tree`, then lazily
unmounted on the host.

What the guest finds on its kernel command line: `rsched.commands=<gateway>/<prefix>`,
`rsched.screens=<gateway>/<prefix>`, `rsched.tz=<zone>`, and `init_on_free=1`. `eth0` (MAC
`52:54:00:d5:01:01`) is the commands' link, `eth1` (`52:54:00:d5:01:02`) the screens'. The gateway
of each also answers DNS for its own link, the commands' only what the rule lets them ask. The guest
itself has no address. At a log-in it makes two network namespaces for the user, one for its commands
and one for its screen, each with its own `lo` and a macvlan device in private mode on the link of its
kind: no user reaches another's `localhost` or address, nor a screen its own user's commands.

What the image provides: `/opt/machine/{root.img,vmlinuz,initrd.img,image-id}`; `image-id` differs
for every build.

## Broker → root helper (`/run/rsched-machine/helper.sock`)

The broker runs as the operator's user. The helper is the only root process, takes requests from
that uid alone, and judges every path itself.

| Request | What it does |
|---|---|
| `{"op": "bind", "uid": int, "entries": TREE}` | adds them to `/run/rsched-machine/stage/<uid>/<path>` → `{"ok": true, "skipped": [str]}`: the optional ones that do not exist |
| `{"op": "unbind", "uid": int, "paths": [str]}` | takes them away, lazily |
| `{"op": "unstage", "uid": int}` | takes the whole stage away |
| `{"op": "firewall", "mode": "allow"\|"block"\|"closed", "addresses": [str], "names": [str]}` | replaces the commands' link rule in one step. Host names are resolved by the broker. `names` are those of the rule: under `allow` the commands' DNS forwarder answers for them alone, under `closed` for none |
| `{"op": "blocked"}` | → `{"ok": true, "blocked": [{"from": str, "to": str, "port": str, "at": float}]}`: what the rule refused since this was last asked, by the user's address on the commands' link |

At its start the helper makes the two links, their base rules (nothing between the links, nothing
into this container but DNS to the link's own gateway, no IPv6) and a DNS forwarder for each; the
commands' link starts `closed`.

## Starting the container

The entrypoint, as root: `python3 -m machine.broker helper &`, then as the operator's user
`python3 -m machine.broker serve` in the foreground, both with `PYTHONPATH` naming the directory
that holds `machine/`. Both refuse to start (exit 78) unless they are confined by the AppArmor
profile `rsched-machine` in enforce mode (`deploy/machine/apparmor/`). Both take the operator's
account from `/etc/rsched-user` and its home from the account, not from `HOME`. The container needs
`SYS_ADMIN`, `NET_ADMIN`, `/dev/kvm`, `/dev/net/tun`, `net.ipv4.ip_forward=1`,
`net.ipv4.icmp_ratelimit=0`, `security_opt: apparmor=rsched-machine` and a stop grace of at least 120 s: on `SIGTERM` the broker
suspends the machine when nothing needs it, and otherwise shuts the guest down cleanly. The container
must end when either process ends: a helper that was restarted alone has forgotten its stages and
its rule.

| Variable | Meaning |
|---|---|
| `MACHINE_SHARE_ROOTS` | the host folders this container mirrors, joined by `:`; required |
| `MACHINE_CHECKOUT` | the scheduler's checkout, with its lock file; required. The broker brings its own copy of the engine's environment (`/opt/rsched-venv`) to that lock file before a lease is given, with `uv`; `busy` while anybody is logged in. A `call` under a run's lease does not ask for it |
| `MACHINE_SYSTEM_SHARES` | what every user sees read-only, joined by `:`: the engine's environment, `src/rsched`, the util library |
| `MACHINE_CPUS`, `MACHINE_HOME_GB`, `MACHINE_ROOT_GB` | 2, 16, 12 |
| `MACHINE_CONTROL`, `MACHINE_STATE` | the two directories above |
