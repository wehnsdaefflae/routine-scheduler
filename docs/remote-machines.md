# Remote machines

A **machine** lets a routine run commands and move files on another host over SSH, for work that needs
hardware the scheduler's box does not have: a GPU, a large build server. The operator registers the host
once under **Settings → Machines**. A routine binds it by name, and its runs act on it through the `remote`
util without ever handling a credential.

A machine is a **binding**, like a model or a connection, and the binding is the grant. The catalog
(`machines:` in `config.yaml`) is the operator's. The routine's own `machines:` list says which entries it
holds, and no run writes either. A run may ask for a catalog machine it lacks (`ask_user` with
`request: "machine:<name>"`): "forever" adds the binding, while "now" covers this run's `remote`
calls only, without the [share](#a-share-files-without-a-transfer-step).

## Setting one up

**Settings → Machines → + set up a machine** opens a dialog of four steps:

1. **Machine**: the host, the name routines will bind and the SSH port. The daemon scans the box's host
   key and pins it.
2. **Login account**: a new **restricted user** (recommended) or an account that already exists. A run
   acts with that account's full rights, so an admin account lets it change anything on the box.
3. **Install the key**: the daemon generates an ed25519 key into the Secrets store as `<NAME>_SSH_KEY`, or
   reuses the key the machine already has. It is installed in one of two ways:
   - **By password**: the daemon logs in once with a password you type and installs the key. The
     password goes only to the box whose host key was pinned, through a helper's environment, and is
     never stored, logged or passed as an argument.
   - **By one pasted line**: you run a single command on the box yourself. The dialog then
     re-tests every few seconds for three minutes.
4. **Done**: the ordinary connection test has passed, over the same path a run uses.

Then bind the machine on a routine's page (*Limits & reach → more → Machines*), or in a conversation's
header.

Description, share, tags and *exclusive* are set afterwards with the row's **edit**. **set up access**
reopens the dialog at step 3, for a box that was reinstalled. **add or edit by hand** shows every field.
Installed keys carry `no-agent-forwarding,no-X11-forwarding,no-port-forwarding`, because a run
needs commands and file transfer and nothing else.

### The catalog entry

| Field | Meaning |
|---|---|
| `host`, `user`, `port` | where to connect and as whom; the port defaults to 22 |
| `key_var` | the **name** of the secret holding the private key: unencrypted ed25519, ECDSA or RSA |
| `host_key` | the host's public key line; empty means no connection is made |
| `workdir` | where detached jobs live, under `.rsched-jobs/`; empty means the login's home |
| `share` | a remote directory to mount for bound routines |
| `exclusive` | run submitted jobs one at a time |
| `description`, `tags` | a summary the model reads, and labels |

No secret lives in the catalog. The model is `config/machines.py`, the routes are `web/settings/machines.py`
and `web/settings/machine_access.py`, and the key and install commands are built in `machines/access.py`.

## Creating the restricted remote user

`deploy/setup-remote-agent-user.sh` runs as root **on the remote host** and creates a login that can use the
hardware without holding the keys to the box. The dialog runs it for you; by hand:

```bash
# on the remote host, with the public key in agent.pub beside the script
AGENT_COOWNER=<admin-user> sudo -E bash setup-remote-agent-user.sh
```

- The user (`agent` by default) has no sudo, a locked password and key-only login.
- It has its own home, never inside an admin's. `AGENT_COOWNER` adds an admin to its group, so that admin
  keeps full access to what the agent produces.
- Its public key is stored root-owned at `/etc/ssh/authorized_keys/<user>`, so the login cannot add keys for
  itself. A line in its own `~/.ssh/authorized_keys` is never read.
- It joins `video` and `render` where they exist, which is what GPU work needs.

The script checks the SSH configuration before reloading it and restores its backup on failure. Running it
again with another key adds that key. The host key is pinned per host, so changing the login user needs no
new scan.

## Using it in a run

The CAPABILITIES section of the prompt lists the bound machines. The run acts through `remote`:

```
remote list                                              # the machines this routine can reach
remote exec gpu-box --command "nvidia-smi"               # run and wait; short commands
remote submit gpu-box --command "python train.py"        # a detached job; answers a job id
remote status gpu-box --job <id>                         # done | running | queued | stopped | pending | nojob
remote logs   gpu-box --job <id>                         # its output so far
remote cancel gpu-box --job <id>                         # end the job's process group
remote queue  gpu-box                                    # who is waiting, in running order
remote push gpu-box --src ./data --dest /srv/data        # upload a file or a directory tree
remote pull gpu-box --src /srv/out.bin --dest ./out.bin  # download a file
remote pubkey gpu-box                                    # the public key a run presents, to reinstall
```

**Use `submit` for anything long.** It starts a process that survives the connection and keeps its log on the
box. Poll `status`, or pass `--notify-webhook` with the routine's own [trigger](triggers.md) URL so the job
fires the routine when it ends. `exec` waits, and keeps no log. Its timeout defaults to slightly less than the
action's, so it can report `timed_out: true` with the output so far. A timeout does not prove the command
stopped, so inspect the box before retrying.

Details that decide whether a command works:

- `~/.local/bin` of the remote user is on `PATH`; no login profile is read.
- `--cwd` accepts a path starting with `~/`.
- `cmd &` inside `exec` still holds the connection's output. Detach fully
  (`nohup cmd > log 2>&1 < /dev/null &`) or use `submit`.
- No environment variable or secret is forwarded to the box.
- A `push` that fails stops there and names what landed, what failed and what was never tried. Repeating it is
  safe.

The engine gives the util two variables: `RSCHED_MACHINES` with the connection details and
`RSCHED_MACHINE_KEYS` with the private keys. They reach only a command that declares them, or that calls a util
that does ([sandboxing](sandboxing.md) § Secrets).

## Exclusive compute: one job at a time, in turns

Two training jobs on one GPU do not run at half speed; they run out of memory. On a machine marked
`exclusive`, `remote submit` takes a **queue ticket** and the box runs the jobs one at a time. The queue is not
a lock: a lock would only refuse, and nothing would record who had asked.

- **Fair share.** Jobs run round-robin across routines, by each routine's oldest waiting ticket, and in order
  within one routine. A routine that asked once does not wait behind one that asked three times.
- **Nobody blocks.** `submit` answers at once with a job id and a position, and the run goes on with
  other work.
- **Every job has a deadline**, `--deadline-hours`, six by default. When it passes, the job is ended and its ticket
  dropped, so a stuck job cannot hold the queue.
- **The truth is on the box.** Tickets are files under the machine's job directory, so the queue
  survives a daemon restart. The daemon mirrors it at most once a minute to
  `<routines>/.control/machine-queue/<name>.json` for the prompt and the console.
- **A machine that cannot be read is UNKNOWN, never free.** The same holds for a mirror older than 15
  minutes. Reading an unreachable box as free would cause the collision the queue prevents.

The queue is cooperative. A person on the box, or an `exec`, bypasses it. The order is defined once, in the
util (`fair_share_order`); `machines/jobqueue.py` only reads it back.

## Root command check

On a machine whose login is root, or can become root, everything a run sends is done as root. While a run
holds such a machine, a decision model rates its calls before they run. `root_check` in `routine.yaml`
(*Limits & reach → Root command check*, or the conversation's capabilities panel) says which:

| Mode | What is rated |
|---|---|
| `remote` (default) | `remote` `exec`, `submit`, `push` and `pull` to a root machine, shown with the five commands last sent there |
| `any` | every tool call, shown with the five before it; except `finish`, `ask_user`, `report`, `wait`, `children`, `do_nothing`, `goal` and `kill` |
| `off` | nothing |

`off` may be written bare or quoted.

The model comes from the routine's `decision` role, or else the instance's
([decision models](decision-models.md)). A probability of risk under 0.5 lets the call run. **At or above it, or
when there is no verdict at all, the call is held**: a run that can ask files a blocking approval showing the
call, the ones before it and the verdict. The operator may approve, decline, or approve and change the mode, for this run
or from now on. A declined or unanswered call does not run, and the run is told. A child run or a
detached task cannot ask, so its held call is refused.

**Who is root is asked of the box**, not guessed from the user name. The probe reads the login's id and groups:
uid 0, or membership in `root`, `sudo`, `admin`, `wheel`, `docker` or `lxd`, counts as root. **A machine that was
never probed counts as root.** The Settings test records the answer in
`<routines>/.control/machine-privilege/<name>.json`, and a run probes a machine without a record once. The record is
void when the host, user or port changes.

**The key follows the check.** Unless the mode is `off`, a root machine's private key reaches only a direct `remote`
call. A script, or a util that calls `remote`, gets the machine's details without its key, because the check
would never see what it sends.

The check covers what runs send through actions. A person on the box, an operator's own slash command, and in
`remote` mode a write into a mounted share all pass unrated, so mount shares from an unprivileged login. The gate is
`engine/asks/rootcheck.py`, the probe `machines/privilege.py`, the modes `permissions/rootmodes.py`.

## A share: files without a transfer step

Set `share` to a remote directory and the engine mounts it with sshfs at `<routine>/mnt/<machine>/` while a run of a
bound routine lasts. Utils and file actions then work on those files as on local ones. The mount carries files, not
compute: a util reading a mounted file still runs on the scheduler's box.

- **The key stays out of every util.** The engine mounts the share itself, with key material in a directory the jail
  hides.
- **It needs no folder grant**, because the mount lies inside the routine's own directory.
- **A mount is proven before it is offered.** The engine waits up to ten seconds for a readable root. Otherwise it
  removes the empty mount point, so nothing can be written to local disk by mistake, and the prompt says
  `SHARE NOT MOUNTED` with the reason. The run goes on without it.
- **It is unmounted on every exit.** What a crash leaves behind is cleared by the next run.
- **`mnt/` is git-ignored**, so remote files never enter the routine's repository.
- **Walking it is slow.** Every entry costs a network round trip, for any routine that walks the routines
  directory, and a silent remote stalls the walk. A util that walks trees should honour `RSCHED_UTIL_TIMEOUT_S`
  and return what it reached.

For heavy random access or memory-mapped files, `pull` the file, work locally and `push` it back. In
Docker the mount needs the FUSE device, `SYS_ADMIN` and AppArmor unconfined, all set in `docker-compose.yml`; on a bare
host install `sshfs`.

## Security

- **Host keys are pinned.** A changed key, or none, refuses the connection. Scan again in Settings if the change was
  legitimate.
- **Keys come from the Secrets store.** `~/.ssh` stays invisible to every util, and a forwarded SSH agent is removed
  from their environment, so nothing routes around the binding.
- **The remote host is not sandboxed.** A command there has the login account's full rights, so use a dedicated
  restricted user.
- **Private keys never enter the prompt, a transcript or the search index.**

## Limits

- One key per machine. Rotating it is an edit in the Secrets store.
- Keys must be unencrypted, since a run has nowhere to type a passphrase.
- Every `remote` call opens its own SSH connection.
