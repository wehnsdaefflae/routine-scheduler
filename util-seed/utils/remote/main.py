# /// script
# dependencies = ["paramiko>=3.4"]
# ///
"""remote — act on a bound remote machine over SSH (reserved: reaches only the machines the routine is bound to).

usage:
  gu remote list [--json]                                    # the machines this routine can reach
  gu remote exec MACHINE --command CMD [--cwd DIR] [--timeout S] [--json]  (alias: run)
                                                             # run CMD, WAIT, return stdout/stderr/exit
  gu remote submit MACHINE --command CMD [--cwd DIR] [--notify-webhook URL]
                   [--deadline-hours H] [--est-minutes N] [--json]
                                                             # start a DETACHED job -> a job id
  gu remote status MACHINE --job ID [--json]                 # done (plus `exit`) | running | queued | stopped | pending | nojob
  gu remote logs MACHINE --job ID [--tail BYTES] [--tail-lines N] [--json]
                                                             # the job's stdout + stderr so far
  gu remote cancel MACHINE --job ID [--json]                 # terminate the job's process group
  gu remote queue MACHINE [--cancel JOBID] [--json]          # an exclusive machine's job queue
  gu remote push MACHINE --src LOCAL --dest REMOTE [--json]  # upload a file or a tree (SFTP)
  gu remote pull MACHINE --src REMOTE --dest LOCAL [--json]  # download a file (SFTP)
  gu remote scan-host HOST [--port N] [--json]               # read a host key line, for pinning
  gu remote pubkey MACHINE [--json]                          # the PUBLIC key we present, to install in authorized_keys
  gu remote test MACHINE [--json]                            # connect + run `true`
  gu remote --selftest
calls: (none)
tags: ssh, remote, machines, gpu, execute
secrets: RSCHED_MACHINES, RSCHED_MACHINE_KEYS, RSCHED_ROUTINE?
net: outbound
fs: roots

Runs commands and moves files on the SSH hosts the routine is BOUND to (Settings → Machines,
then bind on the routine page). The engine injects the bound machines' connection details
(RSCHED_MACHINES) and private keys (RSCHED_MACHINE_KEYS) — you never handle credentials; a
machine you are not bound to is invisible. Host keys are PINNED: a mismatch (or an unscanned
machine) refuses to connect.

Every command this util ships starts with the remote user's own `~/.local/bin` on PATH, where
astral's installer puts `uv` (and with it `gu`) — a non-interactive SSH shell reads no profile,
so without it a tool present in the operator's login shell is simply not found. `--tail` on
`logs` counts BYTES (default 8000); `--tail-lines` counts LINES instead.

BACKGROUNDING A COMMAND IS NOT DETACHING IT. `cd DIR && CMD &` backgrounds the WHOLE and-list:
the subshell that survives still holds this SSH session's stdout and stderr, so the session
cannot finish even though CMD itself is gone. Redirect INSIDE the command and detach from the
session — `nohup CMD > log 2>&1 < /dev/null &` — or, for anything longer than a few seconds,
use `submit`, which is detached by construction and keeps a durable log. When a process is
still holding the pipes as the shell exits, the result says so on stderr instead of hanging.

`status` answers with one JSON object, `--json` or not: `state`, plus `exit` (the code once
`done`, else null). `queued` is waiting for its turn on an exclusive machine: the command has not
run, so a poller keeps waiting. `stopped` is a job whose processes are gone without an exit code,
and `ran` says whether the command had started. `pending` is a job directory whose launch is not
visible yet.

Long jobs (CPU or GPU): `submit` then poll `status`, or pass `--notify-webhook <url>` and let
the job POST the routine's own trigger URL on completion (no polling).

`push --src DIR` copies the tree recursively (parents created before their children). Files go
one at a time in a deterministic order and the FIRST failure STOPS the transfer: the result is
`ok: false` with `uploaded` (what landed), `failed` (the file and its error) and `remaining`
(never attempted). Nothing on the remote is ever deleted, so re-running the same push is safe
and simply re-sends — resume by repeating the command.

`exec --timeout` is an SSH I/O deadline. It DEFAULTS from the action timeout_s this call was
given (less a small margin), so the util reports the timeout — with the output captured up to
that point, `timed_out: true` and exit -1 — instead of being killed by the engine with nothing
to show. A timeout does not guarantee the remote command stopped, and exec has no durable job
log. Inspect existing work before retrying; use submit for long jobs.

NO SECRET FORWARDING. There is deliberately NO flag that carries an environment
variable or a Secrets-store value into a remote command: whatever `exec`/`submit` runs sees
only the environment the REMOTE box gives it. A routine holding, say, PANGRAM_API_KEY here
cannot hand it to a job on a bound machine. This is a known gap, not an oversight to work
around by echoing the value into the command string — that writes the secret into the remote
shell history, the job script on disk, and this instance's own transcript. Until it is
designed, put the credential on the box (its own credential convention, or
`gu remote-service-credentials MACHINE --service …`) and have the remote job read it there.
Closing the gap needs an operator decision, because forwarding means the secret leaves this
instance's sandbox: a generic `--env FOO=$FOO` would let any caller forward anything the
routine holds to any bound machine, which is wider than the `secrets:` header model intends;
a per-call declaration (the util names which vars it will forward, the caller chooses only
among those) keeps that property.

Exclusive is currently WHOLE-MACHINE serialization: CPU-only submitted jobs share the same
queue and lock as GPU jobs. Preserve the operator's exclusive setting; do not bypass it
with exec or detached shells. Resource-class scheduling requires a separately authorized
design, not an inference that idle CPU cores permit overlap.

ONE JOB AT A TIME — an EXCLUSIVE machine. A machine the operator marks `exclusive` is a single
resource: two training jobs on one card do not run half as fast, they run out of VRAM. There,
`submit` does NOT launch the payload — it takes a QUEUE TICKET and returns at once with
`queued: true`, your `position` and how many jobs are `ahead`. The box then starts the waiting
jobs in FAIR-SHARE order: round-robin across ROUTINES by each routine's oldest ticket, FIFO
within one routine, so a routine that submitted three jobs never starves one that submitted one.
Every ticket carries a mandatory deadline (`--deadline-hours`, default 6): past it the job is
killed and its ticket dropped, which is the only self-healing a detached job can have — it
leaves no live process to heartbeat. NOTHING BLOCKS: the submitting run gets its job id
immediately and should spend itself on work that does not need this machine. `queue MACHINE`
reads the box's live tickets, `queue MACHINE --cancel ID` drops one (terminating its job if it
had started). A machine that is not exclusive launches on submit, and there nothing ends a job at
its deadline: the answer reports the one asked for, with `deadline_enforced: false`.

The queue lives ON THE BOX, under the machine's job root, so it survives a scheduler restart and
a human can read it: `.rsched-queue/tickets/` is what waits or runs, `.rsched-queue/round/` the
turns already spent in the round being served, `.rsched-queue/lock` the flock a running job
holds. Every job lives in `.rsched-jobs/<id>/`; a queued one adds a `queue.log` there.

The queue is COOPERATIVE, never enforced, for the same reason the remote host itself is not
sandboxed. It coordinates only the jobs submitted through this util: a person logged into the
box, a `shell` action, or anything else starting work without taking a ticket walks straight
past it and will collide with whatever is running.

--selftest is offline."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import shlex
import socket
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

#: What a call naming no verb prints: the docstring's own usage block, so the two cannot drift.
USAGE = __doc__[__doc__.index("usage:"):__doc__.index("\ncalls:")]

# paramiko is imported only by the functions that open a connection or read a key, so
# --selftest and the tests of everything else need no third-party package.
if TYPE_CHECKING:
    import paramiko

JOBS_DIR = ".rsched-jobs"    # one directory per job, under the machine's job root
QUEUE_DIR = ".rsched-queue"  # tickets and the lock, beside JOBS_DIR (exclusive machines)
#: A detached job cannot heartbeat, so every ticket gets a wall clock.
DEFAULT_DEADLINE_H = 6
QUEUE_POLL_S = 5             # how often a waiting job re-checks whether its turn has come
#: The keys of a ticket this util reports, and the scheduler mirrors. The box's own bookkeeping
#: (the process group, the start stamp) stays on the box.
TICKET_KEYS = ("holder", "job", "submitted", "deadline_s", "est_min", "state")
#: Host-key algorithms asked for when scanning, preferred first. An RSA key is offered under its
#: SHA-2 names: servers refuse `ssh-rsa`, which signs with SHA-1, unless they are old.
SCANNED_KEY_TYPES = ("ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384",
                     "ecdsa-sha2-nistp521", "rsa-sha2-512", "rsa-sha2-256", "ssh-rsa")
#: Every shipped command starts with this: a non-interactive SSH shell sources no profile, so
#: a tool in the user's own ~/.local/bin (`uv`, `gu`) would not be found.
PATH_PREFIX = 'export PATH="$HOME/.local/bin:$PATH"; '

OUTPUT_CAP = 64_000            # characters kept per stream of an `exec`
DEFAULT_EXEC_TIMEOUT_S = 120   # when nothing exported the caller's own deadline
EXEC_TIMEOUT_MARGIN_S = 15     # report a timeout before the engine kills this process group
CONNECT_TIMEOUT_S = 20
SNIPPET_TIMEOUT_S = 30         # one short command of the util's own
_CHUNK = 65_536
_CHANNEL_POLL_S = 0.1          # how often a running command's channel is read
_LINGER_S = 2.0                # grace for output still in flight once the shell has exited

_JOBID_RE = re.compile(r"[A-Za-z0-9_.-]+")
#: What a holder may not contribute to a ticket's file name: a routine addressed by its
#: directory path is no slug.
_HOLDER_UNSAFE_RE = re.compile(r"[^A-Za-z0-9_.-]")


class RemoteError(Exception):
    """A failure the caller can act on, reported as its message alone."""


class ExecTimeout(RemoteError):
    """The deadline passed with the remote shell still running; carries what it had written."""

    def __init__(self, message: str, stdout: str = "", stderr: str = "") -> None:
        super().__init__(message)
        self.stdout, self.stderr = stdout, stderr


# ------------------------------------------------------------------------- the bound machines ---

@dataclass(frozen=True)
class Machine:
    """One bound machine: its catalog entry, and the private key it is reached with."""

    name: str
    host: str = ""
    user: str = ""
    port: int = 22
    host_key: str = ""
    workdir: str = ""
    description: str = ""
    tags: tuple[str, ...] = ()
    exclusive: bool = False
    ready: bool = False
    key: str = field(default="", repr=False)     # private: no message may carry it

    @property
    def root(self) -> str:
        """The remote directory jobs and the queue live under, for use INSIDE a double-quoted
        shell word: the configured workdir verbatim, else `$HOME` for the remote shell to expand.
        """
        return self.workdir.strip() or "$HOME"

    def job_dir(self, jobid: str) -> str:
        return f"{self.root}/{JOBS_DIR}/{jobid}"


def load_machines() -> dict[str, Machine]:
    """The binding the engine injected (RSCHED_MACHINES and RSCHED_MACHINE_KEYS), by name.
    Missing or unreadable means no bound machine, or a machine with no key.
    """
    try:
        keys = {name: pem for name, pem
                in json.loads(os.environ.get("RSCHED_MACHINE_KEYS") or "{}").items()
                if isinstance(pem, str)}
    except (ValueError, TypeError, AttributeError):
        keys = {}
    try:
        return {entry["name"]: _machine(entry, keys.get(entry["name"], ""))
                for entry in json.loads(os.environ.get("RSCHED_MACHINES") or "[]")
                if entry.get("name")}
    except (ValueError, TypeError, AttributeError):
        return {}


def _machine(entry: dict[str, Any], key: str) -> Machine:
    return Machine(name=entry["name"], host=entry.get("host") or "", user=entry.get("user") or "",
                   port=int(entry.get("port") or 22), host_key=entry.get("host_key") or "",
                   workdir=entry.get("workdir") or "",
                   description=entry.get("description") or "",
                   tags=tuple(entry.get("tags") or ()), exclusive=bool(entry.get("exclusive")),
                   ready=bool(entry.get("has_key") and entry.get("has_host_key")), key=key)


def pick(machines: dict[str, Machine], name: str) -> Machine:
    if name not in machines:
        avail = ", ".join(sorted(machines)) or "(none — bind a machine on the routine page)"
        raise RemoteError(f"machine {name!r} is not bound to this routine (available: {avail})")
    return machines[name]


# --------------------------------------------------------------------------------- connecting ---

def hostkey_lines(host: str, port: int, host_key_text: str) -> list[str]:
    """A catalog `host_key` as known_hosts lines for this host and port. It may be an
    ssh-keyscan line ("host type base64"), a .pub file's ("type base64 comment") or a bare
    "type base64", so the key TYPE token anchors the parse, never a position.
    """
    entry_host = host if port == 22 else f"[{host}]:{port}"
    out = []
    for line in host_key_text.splitlines():
        parts = line.split()
        idx = next((i for i, tok in enumerate(parts)
                    if tok.startswith(("ssh-", "ecdsa-", "sk-"))), None)
        if idx is None or len(parts) <= idx + 1:
            continue
        out.append(f"{entry_host} {parts[idx]} {parts[idx + 1]}")
    return out


def load_key(pem: str) -> paramiko.PKey:
    """The private key in `pem`, whichever supported type it is."""
    import paramiko

    buf = pem if pem.endswith("\n") else pem + "\n"
    last: Exception | None = None
    # Not every paramiko release has every class (DSSKey was dropped), so take what is there.
    classes = [getattr(paramiko, n) for n in ("Ed25519Key", "ECDSAKey", "RSAKey", "DSSKey")
               if hasattr(paramiko, n)]
    for cls in classes:
        try:
            return cls.from_private_key(io.StringIO(buf))
        except paramiko.SSHException as exc:      # wrong type / encrypted → try the next
            last = exc
    raise RemoteError(f"could not load the machine's private key ({last}); is it "
                      "unencrypted and a supported type (ed25519/ecdsa/rsa)?")


def connect(machine: Machine) -> paramiko.SSHClient:
    """An authenticated client. Only the catalog's pinned host key is trusted (nobody is there
    to accept a new one), and only the injected key authenticates: no agent, no key on disk.
    """
    import paramiko
    from paramiko.hostkeys import HostKeyEntry

    name, host, port = machine.name, machine.host, machine.port
    if not machine.host_key.strip():
        raise RemoteError(f"machine {name!r} has no pinned host key — scan it in "
                          "Settings → Machines before a run can connect")
    if not machine.key:
        raise RemoteError(f"machine {name!r} has no private key available — set its key_var "
                          "secret in Settings → Secrets")
    client = paramiko.SSHClient()
    store = client.get_host_keys()
    for line in hostkey_lines(host, port, machine.host_key):
        entry = HostKeyEntry.from_line(line)
        if entry:
            for hn in entry.hostnames:
                store.add(hn, entry.key.get_name(), entry.key)
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    try:
        client.connect(hostname=host, port=port, username=machine.user,
                       pkey=load_key(machine.key), timeout=CONNECT_TIMEOUT_S,
                       banner_timeout=CONNECT_TIMEOUT_S, auth_timeout=CONNECT_TIMEOUT_S,
                       look_for_keys=False, allow_agent=False)
    except paramiko.BadHostKeyException as exc:
        raise RemoteError(f"host key MISMATCH for {name!r} — the server's key differs from the "
                          f"pinned one; if the host legitimately changed, re-scan it in "
                          f"Settings → Machines ({exc})") from exc
    except paramiko.AuthenticationException as exc:
        raise RemoteError(f"authentication failed for {machine.user}@{host} — is the machine's "
                          f"public key in its authorized_keys? ({exc})") from exc
    except (OSError, paramiko.SSHException) as exc:
        raise RemoteError(f"could not connect to {name!r} ({host}:{port}): {exc}") from exc
    return client


@contextmanager
def session(machine: Machine) -> Iterator[paramiko.SSHClient]:
    """One connection to `machine`, closed on every way out."""
    client = connect(machine)
    try:
        yield client
    finally:
        client.close()


# --------------------------------------------------------------------- running one command ---

HELD_CHANNEL_NOTE = (
    "[remote] the command exited but left a process holding this SSH session's stdout/stderr, "
    "so anything written after this point is lost. Background work must redirect INSIDE the "
    "command and detach from the session — `nohup CMD > log 2>&1 < /dev/null &` — and note that "
    "`cd DIR && CMD &` backgrounds the WHOLE and-list, i.e. a subshell that keeps these pipes "
    "open. For anything longer than a few seconds use `remote submit`, which is detached by "
    "construction and keeps a durable log.")


def _drain(chan: paramiko.Channel, out: bytearray, err: bytearray) -> None:
    """Move whatever has arrived off the channel into the buffers. Never blocks."""
    while chan.recv_ready():
        chunk = chan.recv(_CHUNK)
        if not chunk:
            break
        out += chunk
    while chan.recv_stderr_ready():
        chunk = chan.recv_stderr(_CHUNK)
        if not chunk:
            break
        err += chunk


def run_command(client: paramiko.SSHClient, command: str, timeout: int,
                cwd: str = "") -> tuple[int, str, str]:
    """Run ONE command on an open connection; `(exit, stdout, stderr)`.

    It ends when the remote SHELL exits, not when its pipes reach EOF: a process the command left
    behind can hold them open for good, and waiting would lose what the shell already printed.
    Such a holder is named on stderr. Raises `ExecTimeout` when the shell outlives `timeout`.
    """
    if cwd:
        # `;`, not `&&`: joined by `&&`, a command ending in `&` would background the `cd` too,
        # as a subshell that keeps this session's pipes open.
        command = f"cd {shell_path(cwd)} || exit 1; {command}"
    _stdin, stdout, _stderr = client.exec_command(PATH_PREFIX + command, timeout=timeout)
    chan = stdout.channel
    out, err = bytearray(), bytearray()
    deadline = time.monotonic() + timeout
    while not chan.exit_status_ready():
        _drain(chan, out, err)
        if time.monotonic() >= deadline:
            raise ExecTimeout(f"SSH I/O timeout after {timeout}s",
                              out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))
        time.sleep(_CHANNEL_POLL_S)
    linger = time.monotonic() + _LINGER_S
    while not chan.eof_received and time.monotonic() < linger:
        _drain(chan, out, err)
        time.sleep(_CHANNEL_POLL_S)
    _drain(chan, out, err)
    code = chan.recv_exit_status()
    held = not chan.eof_received
    chan.close()
    text_err = err.decode("utf-8", "replace")
    if held:
        text_err = (text_err + "\n" + HELD_CHANNEL_NOTE) if text_err else HELD_CHANNEL_NOTE
    return code, out.decode("utf-8", "replace"), text_err


def ask(machine: Machine, command: str, timeout: int = SNIPPET_TIMEOUT_S) -> tuple[int, str, str]:
    """Run one command of the util's own over a connection of its own."""
    with session(machine) as client:
        return run_command(client, command, timeout)


def shell_path(path: str) -> str:
    """`path` as ONE word for the remote shell, a leading `~` still meaning the remote home
    (which quoting the whole path would make a directory named `~`).
    """
    if path == "~":
        return '"$HOME"'
    if path.startswith("~/"):
        return '"$HOME"/' + shlex.quote(path[2:])
    return shlex.quote(path)


def default_exec_timeout() -> int:
    """The engine's own deadline for this call (RSCHED_UTIL_TIMEOUT_S) less a margin, so a
    timeout is reported with the output so far instead of this process being killed.
    """
    try:
        budget = int(os.environ.get("RSCHED_UTIL_TIMEOUT_S", ""))
    except ValueError:
        return DEFAULT_EXEC_TIMEOUT_S
    return max(budget - EXEC_TIMEOUT_MARGIN_S, 10) if budget > 0 else DEFAULT_EXEC_TIMEOUT_S


def capped(text: str, cap: int = OUTPUT_CAP) -> tuple[str, bool]:
    """`(text, whether it was cut)`: over the cap, 70% head and 30% tail around a marker."""
    if len(text) <= cap:
        return text, False
    head, tail = int(cap * 0.7), cap - int(cap * 0.7)
    return text[:head] + f"\n...[{len(text) - cap} chars omitted]...\n" + text[-tail:], True


# ------------------------------------------------------------- detached jobs: what is shipped ---

def _write_file(content: str, dest: str) -> str:
    """Shell that writes `content` to the double-quotable path `dest`; base64 carries it, so
    nothing in it needs quoting.
    """
    encoded = base64.b64encode(content.encode()).decode()
    return f"printf %s '{encoded}' | base64 -d > \"{dest}\"; "


def _detach(script: str) -> str:
    """Shell that starts `$JOBDIR/<script>` in a session of its own, so it outlives this one and
    `pgid` names the ONE process group `status` asks about and `cancel` signals.
    """
    return ("setsid bash -c 'cd \"$1\" || exit 1; echo $$ > pgid; bash " + script
            + "' _ \"$JOBDIR\" >/dev/null 2>&1 & ")


def build_job_script(command: str, jobid: str, cwd: str, webhook: str) -> str:
    """`job.sh`, run in the job's directory: the command with its streams going to `stdout` and
    `stderr` there, its exit code to `exit`, then the webhook. `cwd` moves only the command.
    """
    inner = f"cd {shell_path(cwd)} || exit 1\n{command}\n" if cwd else f"{command}\n"
    # A SUBSHELL, not a { } group: a command ending in `exit N` must not skip the exit file.
    lines = [PATH_PREFIX.strip(), "(", inner, ") > stdout 2> stderr < /dev/null",
             "code=$?", "echo $code > exit"]
    if webhook:
        url = base64.b64encode(webhook.encode()).decode()   # so the URL needs no quoting
        lines.append(
            f'url="$(echo {url} | base64 -d)"; '
            f'curl -fsS -m 20 -X POST "$url" -H "Content-Type: application/json" '
            f'-d "{{\\"job\\":\\"{jobid}\\",\\"exit\\":$code}}" >/dev/null 2>&1 || true')
    return "\n".join(lines) + "\n"


def build_launcher(job_dir: str, jobid: str, job_script: str) -> str:
    """`submit` where jobs start at once: write the job, launch it detached, print its id."""
    return (f'set -e; JOBDIR="{job_dir}"; mkdir -p "$JOBDIR"; '
            + _write_file(job_script, "$JOBDIR/job.sh") + _detach("job.sh") + f"echo {jobid}")


# ------------------------------------------------------- the on-box queue (exclusive machines) ---

#: `.rsched-queue/queue.py`, the whole on-box half of the queue. A string because a util is one
#: file, stdlib-only and plain because the box's own python3 runs it. `fair_share_order` in it is
#: the only definition of the order: everything else reads the box's answer and never re-sorts.
QUEUE_SCRIPT = '''#!/usr/bin/env python3
"""The on-box half of the routine scheduler's fair-share job queue, written here by the
scheduler's `remote` util. Safe to read, and to run by hand:

  python3 queue.py list           every live ticket, JSON, in the order the box will start them
  python3 queue.py head JOB PGID  record PGID on JOB's ticket; print yes | no | gone
  python3 queue.py claim JOB      mark JOB running (stamps when it started)
  python3 queue.py drop JOB       remove JOB's ticket
  python3 queue.py cancel JOB     kill JOB's process group and remove its ticket

Layout, all of it beside this file: `tickets/` is what is waiting or running, `round/` is the
turns already spent in the round being served (see ROUND below), `lock` is the flock file a
running job holds.

Every command PRUNES first: a ticket whose recorded process group has died is taken out, and one
past its deadline has whatever is left of its job killed before it goes. A detached job leaves no
live process to heartbeat, so that wall clock is the queue's only self-healing.

COOPERATIVE, never enforced. This coordinates the jobs submitted through the scheduler and
nothing else - a person working on this box collides with them as freely as ever.
"""
import json
import os
import signal
import sys
from datetime import datetime, timezone
from itertools import zip_longest

HERE = os.path.dirname(os.path.abspath(__file__))
TICKETS = os.path.join(HERE, "tickets")
# The turns already SPENT in the round now being served. Without them, removing the ticket that
# just ran hands the next turn straight back to the same holder, and the round-robin becomes FIFO.
ROUND = os.path.join(HERE, "round")
MAX_ROUND = 200


def _now():
    return datetime.now(timezone.utc)


def _load(where):
    """[(path, ticket)] for every parseable ticket file in `where`, oldest first (the name
    starts with the submit stamp). A half-written one is skipped, never deleted - both writers
    rename into place, so an unreadable file is a passing glimpse."""
    out = []
    try:
        names = sorted(os.listdir(where))
    except OSError:
        return out
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(where, name)
        try:
            with open(path, encoding="utf-8") as fh:
                ticket = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(ticket, dict) and ticket.get("job"):
            out.append((path, ticket))
    return out


def _alive(pgid):
    """Does that process GROUP still exist? EPERM means it does and is not ours to signal."""
    try:
        os.killpg(int(pgid), 0)
    except PermissionError:
        return True
    except (OSError, TypeError, ValueError):
        return False
    return True


def _expired(ticket):
    """Has the ticket outlived its allowance, measured from wherever its CURRENT state began -
    the start for a running job (the same clock its own `timeout` enforces), the submit for one
    still waiting, so a job nobody ever started does not hold a place forever? A stamp we cannot
    read counts as unexpired: dropping a ticket we failed to parse would free the card under a
    job that is still on it.
    """
    try:
        began = datetime.fromisoformat(str(ticket.get("started") or ticket.get("submitted")))
        allowance = float(ticket.get("deadline_s") or 0)
    except (TypeError, ValueError):
        return False
    if began.tzinfo is None:
        began = began.replace(tzinfo=timezone.utc)
    return allowance > 0 and (_now() - began).total_seconds() > allowance


def _kill(ticket):
    pgid = ticket.get("pgid")
    if pgid is not None and _alive(pgid):
        try:
            os.killpg(int(pgid), signal.SIGTERM)
        except (OSError, TypeError, ValueError):
            pass


def _unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _write(path, ticket):
    tmp = path + ".tmp"          # not a .json name, so a concurrent reader never sees it
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(ticket, fh)
    os.replace(tmp, path)


def _find(live, job):
    for path, ticket in live:
        if str(ticket.get("job")) == job:
            return path, ticket
    return None, None


def _retire(path, ticket):
    """Take a ticket out of the queue. One that actually RAN leaves a marker in `round/`, because
    its holder has now had the card and must not be handed it again while someone else is still
    waiting. One that never started is simply deleted: no turn was taken, so its holder keeps the
    place it was in.
    """
    if not (ticket.get("started") or ticket.get("state") == "running"):
        _unlink(path)
        return
    try:
        os.makedirs(ROUND, exist_ok=True)
        ticket["state"] = "done"
        _write(path, ticket)
        os.replace(path, os.path.join(ROUND, os.path.basename(path)))
    except OSError:
        _unlink(path)


def prune():
    """Drop every ticket that no longer stands for live, in-time work. Returns
    (still waiting or running, turns already spent in this round).
    """
    live = []
    for path, ticket in _load(TICKETS):
        gone = ticket.get("pgid") is not None and not _alive(ticket["pgid"])
        if _expired(ticket):
            _kill(ticket)     # normally a no-op: the job's own `timeout` got there first
            gone = True
        if gone:
            _retire(path, ticket)
            continue
        live.append((path, ticket))
    spent = _load(ROUND)
    if not live:
        for path, _ticket in spent:   # nobody is waiting: the round is over, the next starts even
            _unlink(path)
        spent = []
    elif len(spent) > MAX_ROUND:      # a round nobody ever finishes must not grow without bound
        for path, _ticket in spent[:len(spent) - MAX_ROUND]:
            _unlink(path)
        spent = spent[len(spent) - MAX_ROUND:]
    return live, spent


def fair_share_order(tickets):
    """Round-robin across HOLDERS by each holder's oldest ticket, FIFO within one holder: three
    tickets from A and one from B run A, B, A, A."""
    by_holder = {}
    for t in sorted(tickets, key=lambda t: str(t.get("submitted") or "")):
        by_holder.setdefault(str(t.get("holder") or "?"), []).append(t)
    # by oldest ticket, so a newcomer joins the end of the rotation
    holders = sorted(by_holder, key=lambda h: str(by_holder[h][0].get("submitted") or ""))
    return [t for row in zip_longest(*(by_holder[h] for h in holders)) for t in row
            if t is not None]


def main(argv):
    op = argv[0] if argv else "list"
    live, spent = prune()
    # The rotation is derived over this round's SPENT turns AND what is still waiting, then
    # filtered down to what can actually be started.
    waiting = {str(t.get("job")) for _path, t in live}
    order = [t for t in fair_share_order([t for _path, t in spent] + [t for _path, t in live])
             if str(t.get("job")) in waiting]
    if op == "list":
        print(json.dumps(order))
        return 0
    if len(argv) < 2:
        print("usage: queue.py {list | head JOB PGID | claim JOB | drop JOB | cancel JOB}",
              file=sys.stderr)
        return 2
    job = argv[1]
    path, ticket = _find(live, job)
    if op == "head":
        if ticket is None:
            print("gone")       # pruned while we waited - the job must not start
            return 0
        pgid = argv[2] if len(argv) > 2 else ""
        if pgid.isdigit() and str(ticket.get("pgid") or "") != pgid:
            ticket["pgid"] = int(pgid)   # from here a killed waiter's ticket cleans itself up
            _write(path, ticket)
        print("yes" if order and str(order[0].get("job")) == job else "no")
        return 0
    if ticket is None:
        print("no ticket for " + job, file=sys.stderr)
        return 1
    if op == "claim":
        ticket["state"] = "running"
        ticket["started"] = _now().isoformat()
        _write(path, ticket)
        return 0
    if op == "cancel":
        _kill(ticket)
    elif op != "drop":
        print("unknown command " + repr(op), file=sys.stderr)
        return 2
    _retire(path, ticket)
    print("cancelled" if op == "cancel" else "dropped")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


#: `wrapper.sh`, what an exclusive machine launches in place of `job.sh`. Two conditions gate the
#: start and do different jobs: being at the HEAD of the order is the FAIRNESS, the non-blocking
#: flock is the EXCLUSION. Polling, not blocking on the lock, keeps the order the queue's own and
#: not the kernel's order of arrival.
WRAPPER = r'''exec >> queue.log 2>&1
JOB=@JOB@
PGID="$(cat pgid 2>/dev/null)"
cleanup() {
  trap - EXIT INT TERM
  python3 @Q@ drop "$JOB" || true
  # one signal collects whatever the payload left behind on the card. It reaches this shell
  # too - by then the ticket is gone and the exit file written, so nothing is lost.
  [ -n "$PGID" ] && kill -TERM -"$PGID" 2>/dev/null
  true
}
trap cleanup EXIT INT TERM
exec 9> @LOCK@
while : ; do
  TURN="$(python3 @Q@ head "$JOB" "$PGID" 2>/dev/null)"
  if [ "$TURN" = gone ]; then
    echo "queue: this ticket was dropped before the job started (its deadline passed, or it was cancelled) - the payload never ran" >> stderr
    echo 75 > exit
    exit 75
  fi
  [ "$TURN" = yes ] && flock -n 9 && break
  sleep @POLL@
done
python3 @Q@ claim "$JOB" || true
echo "queue: started $(date -Is)"
# --foreground keeps the payload in THIS process group: by default `timeout` moves it to one of its
# own, where a cancel's signals never reach it and it stays on the card under the next job
timeout --foreground -k 30 @DEADLINE@ bash job.sh 9>&-
code=$?
[ -f exit ] || echo $code > exit
echo "queue: finished $(date -Is) code=$code"
'''


def build_wrapper(jobid: str, root: str, deadline_s: int) -> str:
    """The wrapper for one job. It runs in the job's directory, so the files `status`, `logs` and
    `cancel` read are the same as an unqueued job's, and narrates its own wait to `queue.log`.
    """
    return (WRAPPER.replace("@JOB@", jobid)
            .replace("@Q@", f'"{root}/{QUEUE_DIR}/queue.py"')
            .replace("@LOCK@", f'"{root}/{QUEUE_DIR}/lock"')
            .replace("@POLL@", str(QUEUE_POLL_S))
            .replace("@DEADLINE@", str(deadline_s)))


# Checked before anything is written: on a box without these a job would silently never start.
_NEEDS_PYTHON = ('command -v python3 >/dev/null || { echo "this machine needs python3 for the job '
                 'queue" >&2; exit 127; }; ')
_NEEDS_FLOCK = ('command -v flock >/dev/null || { echo "this machine needs flock (util-linux) '
                'for the job queue" >&2; exit 127; }; ')


def build_queue_command(root: str, operation: str) -> str:
    """One `queue.py` operation. The script is rewritten first on every call, so a machine never
    submitted to answers "empty" and every box runs the current version.
    """
    return ("set -e; " + _NEEDS_PYTHON
            + f'QDIR="{root}/{QUEUE_DIR}"; mkdir -p "$QDIR/tickets"; '
            + _write_file(QUEUE_SCRIPT, "$QDIR/queue.py")
            + f'python3 "$QDIR/queue.py" {operation}')


def build_queued_launcher(machine: Machine, ticket: dict[str, Any], job_script: str) -> str:
    """`submit` on an exclusive machine: write the job and its ticket, READ THE QUEUE, then launch
    the waiting wrapper. Read before the launch, so the position reported is the one the ticket
    took. stdout is the queue's JSON and nothing else.
    """
    root, jobid = machine.root, ticket["job"]
    name = ticket_name(ticket["holder"], jobid, ticket["submitted"])
    return ("set -e; " + _NEEDS_PYTHON + _NEEDS_FLOCK
            + f'QDIR="{root}/{QUEUE_DIR}"; JOBDIR="{machine.job_dir(jobid)}"; '
            + 'mkdir -p "$QDIR/tickets" "$JOBDIR"; '
            + _write_file(QUEUE_SCRIPT, "$QDIR/queue.py")
            + _write_file(job_script, "$JOBDIR/job.sh")
            + _write_file(build_wrapper(jobid, root, ticket["deadline_s"]), "$JOBDIR/wrapper.sh")
            + f'T="$QDIR/tickets/{name}"; '
            # by rename: a reader must never see half a ticket
            + _write_file(json.dumps(ticket), "$T.tmp") + 'mv "$T.tmp" "$T"; '
            + 'Q="$(python3 "$QDIR/queue.py" list)"; ' + _detach("wrapper.sh") + 'printf %s "$Q"')


def ticket_name(holder: str, jobid: str, submitted: str) -> str:
    """A ticket's file name. The queue reads the JSON inside, so replacing what is unsafe in the
    holder loses nothing; `status` finds a job's ticket by the `-<jobid>.json` ending.
    """
    return f"{submitted}-{_HOLDER_UNSAFE_RE.sub('_', holder) or 'unknown'}-{jobid}.json"


def _ticket_view(ticket: dict[str, Any]) -> dict[str, Any]:
    return {k: ticket.get(k) for k in TICKET_KEYS}


# ------------------------------------------------------------------------------------ the verbs ---
# Each returns its payload, which names the verb and is what --json prints. `exit_code` reads
# the outcome off it: a payload carrying `error` is a failure that still has something to show.

def cmd_list(machines: dict[str, Machine]) -> dict[str, Any]:
    return {"command": "list", "machines": [
        {"name": m.name, "host": m.host, "user": m.user, "port": m.port,
         "description": m.description, "tags": list(m.tags), "ready": m.ready}
        for _name, m in sorted(machines.items())]}


def cmd_exec(machine: Machine, command: str, timeout: int, cwd: str) -> dict[str, Any]:
    """Run and wait. A timeout is reported with the output so far and how to recover."""
    timed_out = False
    with session(machine) as client:
        try:
            code, out, err = run_command(client, command, timeout, cwd)
        except ExecTimeout as exc:
            timed_out, code, out, err = True, -1, exc.stdout, exc.stderr
    out, out_cut = capped(out)
    err, err_cut = capped(err)
    payload = {"command": "exec", "machine": machine.name, "exit": code, "stdout": out,
               "stderr": err, "truncated": out_cut or err_cut}
    if timed_out:
        payload["timed_out"] = True
        payload["error"] = (
            f"remote exec on {machine.name!r} hit its SSH I/O timeout (--timeout {timeout}s), "
            "which defaults from the action timeout_s this util was given. The remote command "
            "may still be running; anything it printed after the deadline is unavailable. Check "
            "its state before retrying to avoid duplicate work. For long jobs use `remote submit` "
            "then `status`/`logs`; submit respects the exclusive machine queue.")
    return payload


def cmd_submit(machine: Machine, command: str, cwd: str, webhook: str, *,
               deadline_h: float = DEFAULT_DEADLINE_H, est_min: int = 0) -> dict[str, Any]:
    """Start a detached job; on an exclusive machine, queue one. Only the queue enforces the
    deadline, so elsewhere the payload says that it does not.
    """
    if not deadline_h > 0:           # NaN too
        raise RemoteError(f"--deadline-hours must be positive, got {deadline_h!r}: a non-positive "
                          "wall-clock allowance can never be honoured.")
    try:                             # before the launch: a failure after it loses the job's id
        deadline = datetime.now(timezone.utc) + timedelta(hours=deadline_h)
    except OverflowError as exc:
        raise RemoteError(f"--deadline-hours is out of range: {deadline_h!r}") from exc
    jobid = uuid.uuid4().hex[:16]
    script = build_job_script(command, jobid, cwd, webhook)
    payload = {"command": "submit", "machine": machine.name, "job": jobid,
               "job_dir": machine.job_dir(jobid), "notify_webhook": webhook or None}
    if machine.exclusive:
        return payload | _submit_queued(machine, jobid, script, deadline_h, est_min)
    _submitted(ask(machine, build_launcher(machine.job_dir(jobid), jobid, script)))
    return payload | {"deadline_hours": deadline_h, "deadline": deadline.isoformat(),
                      "deadline_enforced": False}


def _submitted(answer: tuple[int, str, str]) -> str:
    """The stdout of a launch that worked."""
    code, out, err = answer
    if code != 0:
        raise RemoteError(f"submit failed (exit {code}): {err.strip() or out.strip()}")
    return out


def _submit_queued(machine: Machine, jobid: str, script: str, deadline_h: float,
                   est_min: int) -> dict[str, Any]:
    """Take a ticket instead of the machine: what `submit` adds to its payload."""
    submitted = datetime.now(timezone.utc)
    deadline_s = max(60, int(float(deadline_h) * 3600))
    # From the environment, never an argument, so a routine cannot take another's turns.
    holder = (os.environ.get("RSCHED_ROUTINE") or "").strip() or "unknown"
    ticket = {"holder": holder, "job": jobid, "submitted": submitted.isoformat(),
              "deadline_s": deadline_s, "est_min": int(est_min or 0), "state": "waiting"}
    out = _submitted(ask(machine, build_queued_launcher(machine, ticket, script), timeout=60))
    try:
        order = [t for t in json.loads(out or "[]") if isinstance(t, dict)]
    except ValueError:
        order = []           # the job is queued all the same: only its position is unknown
    position = next((i for i, t in enumerate(order, 1) if str(t.get("job")) == jobid), None)
    return {"queued": True, "holder": holder, "position": position,
            "ahead": (position - 1) if position else 0, "est_min": ticket["est_min"],
            "deadline": (submitted + timedelta(seconds=deadline_s)).isoformat(),
            "queue": [_ticket_view(t) for t in order]}


def _checked_job(jobid: str) -> str:
    """`jobid`, refused unless it is safe to embed in a shell word."""
    if not _JOBID_RE.fullmatch(jobid):
        raise RemoteError(f"invalid job id {jobid!r} (expected [A-Za-z0-9_.-])")
    return jobid


def _on_job(machine: Machine, jobid: str, snippet: str) -> str:
    """What `snippet` prints, run with `$JOBDIR` naming this job's directory."""
    job_dir = machine.job_dir(_checked_job(jobid))
    _code, out, _err = ask(machine, f'JOBDIR="{job_dir}"; {snippet}')
    return out


# Prints exit=<code> | queued | running | stopped | never-ran | pending | nojob. A queued job's
# wrapper is as alive as a running job, so the TICKET says which it is; `stdout` exists from the
# moment the command starts. The group is looked at first: a job that ends in between has written
# its exit code by then.
_STATUS = r'''
PG="$(cat "$JOBDIR/pgid" 2>/dev/null)"
[ -n "$PG" ] && kill -0 -"$PG" 2>/dev/null && ALIVE=1 || ALIVE=
if [ -s "$JOBDIR/exit" ]; then echo "exit=$(cat "$JOBDIR/exit")"
elif [ -n "$PG" ] && [ -z "$ALIVE" ]; then
  [ -f "$JOBDIR/stdout" ] && echo stopped || echo never-ran
elif grep -rs '"state": "waiting"' "@QDIR@/tickets" | grep -qF -e "-@JOB@.json:"; then echo queued
elif [ -n "$ALIVE" ]; then echo running
elif [ -d "$JOBDIR" ]; then echo pending
else echo nojob; fi
'''


def cmd_status(machine: Machine, jobid: str) -> dict[str, Any]:
    snippet = (_STATUS.replace("@QDIR@", f"{machine.root}/{QUEUE_DIR}")
               .replace("@JOB@", _checked_job(jobid)))
    return {"command": "status", "machine": machine.name, "job": jobid,
            **decode_status(_on_job(machine, jobid, snippet).strip())}


def decode_status(token: str) -> dict[str, Any]:
    """The caller-facing state for one token of `_STATUS`."""
    if token.startswith("exit="):
        return {"state": "done", "exit": int(token.removeprefix("exit="))}
    if token in ("stopped", "never-ran"):
        return {"state": "stopped", "exit": None, "started": False, "ran": token == "stopped"}
    state: dict[str, Any] = {"state": token, "exit": None}
    if token in ("running", "queued", "pending"):
        state["started"] = token == "running"
    return state


def cmd_logs(machine: Machine, jobid: str, tail: int, tail_lines: int = 0) -> dict[str, Any]:
    """The end of both streams: `tail` BYTES of each, or `tail_lines` lines when given."""
    sel = f"-n {int(tail_lines)}" if tail_lines else f"-c {int(tail)}"
    out = _on_job(machine, jobid,
                  f'echo "===STDOUT==="; tail {sel} "$JOBDIR/stdout" 2>/dev/null; '
                  f'echo; echo "===STDERR==="; tail {sel} "$JOBDIR/stderr" 2>/dev/null')
    stdout, _, stderr = out.partition("===STDERR===")
    return {"command": "logs", "machine": machine.name, "job": jobid,
            "stdout": stdout.replace("===STDOUT===", "", 1).strip(), "stderr": stderr.strip()}


# A delivered signal is not a dead process, so the group is looked at again after each one.
_CANCEL = r'''
PG="$(cat "$JOBDIR/pgid" 2>/dev/null)"
if [ -z "$PG" ]; then echo "not running"; exit 0; fi
if ! kill -0 -"$PG" 2>/dev/null; then echo "not running"; exit 0; fi
kill -TERM -"$PG" 2>/dev/null
for _ in 1 2 3 4 5 6 7 8 9 10; do
  kill -0 -"$PG" 2>/dev/null || { echo cancelled; exit 0; }
  sleep 0.5
done
kill -KILL -"$PG" 2>/dev/null
for _ in 1 2 3 4 5 6; do
  kill -0 -"$PG" 2>/dev/null || { echo "cancelled (SIGKILL)"; exit 0; }
  sleep 0.5
done
echo "still_running pgid=$PG"
'''


def cmd_cancel(machine: Machine, jobid: str) -> dict[str, Any]:
    """Terminate a job's process group and report what was ACHIEVED: a survivor is an error."""
    result = _on_job(machine, jobid, _CANCEL).strip()
    survived = result.startswith("still_running")
    payload = {"command": "cancel", "machine": machine.name, "job": jobid, "result": result,
               "ok": not survived}
    if survived:
        payload["error"] = (
            f"cancel FAILED: job {jobid} survived SIGTERM and SIGKILL on {machine.name!r} "
            f"({result}). It is STILL RUNNING and its queue ticket is still held — "
            "check it with `gu remote status` / `gu remote queue` before retrying.")
    return payload


def cmd_queue(machine: Machine, cancel_job: str) -> dict[str, Any]:
    """An exclusive machine's live tickets in the order the BOX gave them, which only it can
    derive: the order also depends on turns already spent. Reading prunes dead tickets there.
    `cancel_job` first drops one ticket, terminating its job if it had started.
    """
    if cancel_job:
        _checked_job(cancel_job)
    if not machine.exclusive:
        # No queue at all, which must not read as an empty one.
        if cancel_job:
            raise RemoteError(f"machine {machine.name!r} is not exclusive, so its jobs are not "
                              "queued and there is no ticket to cancel (use `cancel --job`)")
        return {"command": "queue", "machine": machine.name, "exclusive": False, "tickets": []}
    result = ""
    with session(machine) as client:
        if cancel_job:
            _code, out, err = run_command(
                client, build_queue_command(machine.root, f"cancel {cancel_job}"),
                SNIPPET_TIMEOUT_S)
            result = out.strip() or err.strip()
        code, out, err = run_command(client, build_queue_command(machine.root, "list"),
                                     SNIPPET_TIMEOUT_S)
    if code != 0:
        raise RemoteError(f"could not read {machine.name}'s job queue (exit {code}): "
                          f"{err.strip() or out.strip()}")
    try:
        tickets = [t for t in json.loads(out or "[]") if isinstance(t, dict)]
    except ValueError as exc:
        raise RemoteError(f"{machine.name} did not return a readable job queue: "
                          f"{out[:200]!r}") from exc
    payload = {"command": "queue", "machine": machine.name, "exclusive": True,
               "tickets": [_ticket_view(t) for t in tickets]}
    if cancel_job:
        payload |= {"cancelled": cancel_job, "result": result}
    return payload


def _sftp_path(path: str) -> str:
    """SFTP expands no `~`, but a relative path starts at the remote home."""
    return path.removeprefix("~/")


def plan_push_tree(src: str, dest: str) -> tuple[list[str], list[tuple[str, str]]]:
    """`(remote directories, [(local file, remote path)])` for a local tree, in a fixed order with
    every directory after its parent. Sockets, fifos and broken links are left out.
    """
    src_root = src.rstrip(os.sep) or src
    dest_root = _sftp_path(dest).rstrip("/") or _sftp_path(dest)
    dirs: list[str] = []
    files: list[tuple[str, str]] = []
    for cur, subdirs, filenames in os.walk(src_root):
        subdirs.sort()
        rel = os.path.relpath(cur, src_root)
        remote = dest_root if rel == "." else f"{dest_root}/" + rel.replace(os.sep, "/")
        dirs.append(remote)
        files += [(local, f"{remote}/{fn}") for fn in sorted(filenames)
                  if os.path.isfile(local := os.path.join(cur, fn))]
    return dirs, files


def _sftp_mkdir(sftp: paramiko.SFTPClient, path: str) -> None:
    """Create a remote directory unless something is there already."""
    with suppress(OSError):
        sftp.stat(path)
        return
    try:
        sftp.mkdir(path)
    except OSError as exc:
        try:
            sftp.stat(path)          # somebody else created it meanwhile
        except OSError:
            raise RemoteError(f"could not create remote directory {path}: {exc}") from exc


def cmd_push(machine: Machine, src: str, dest: str) -> dict[str, Any]:
    """Upload a file, or a directory tree. The first file that fails stops a tree, and the
    payload says what landed, what failed and what was never tried. Nothing remote is deleted.
    """
    if not os.path.exists(src):
        raise RemoteError(f"local path not found: {src}")
    is_dir = os.path.isdir(src)
    if not is_dir and not os.path.isfile(src):
        raise RemoteError(f"local path is neither a file nor a directory: {src}")
    payload: dict[str, Any] = {"command": "push", "machine": machine.name, "src": src, "dest": dest}
    with session(machine) as client:
        sftp = client.open_sftp()
        if not is_dir:
            sftp.put(src, _sftp_path(dest))
            return payload | {"bytes": os.path.getsize(src), "ok": True}
        dirs, files = plan_push_tree(src, dest)
        for path in dirs:
            _sftp_mkdir(sftp, path)
        uploaded: list[str] = []
        total, failure = 0, {}
        for i, (local, remote) in enumerate(files):
            try:
                sftp.put(local, remote)
            except OSError as exc:
                failure = {"failed": {"src": local, "dest": remote, "error": str(exc)},
                           "remaining": [later for later, _remote in files[i + 1:]]}
                break
            total += os.path.getsize(local)
            uploaded.append(remote)
    return payload | {"directory": True, "ok": not failure, "files": len(uploaded),
                      "bytes": total, "dirs": len(dirs), "uploaded": uploaded} | failure


def resolve_pull_dest(src: str, dest: str) -> str:
    """The local file a pull writes, its parent directory created: inside `dest` under the
    source's own name when `dest` is a directory.
    """
    if os.path.isdir(dest):
        dest = os.path.join(dest, os.path.basename(src))
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    return dest


def cmd_pull(machine: Machine, src: str, dest: str) -> dict[str, Any]:
    """Download ONE file. It arrives under a temporary name beside `dest` and is renamed when
    whole, so a failed transfer neither leaves a fragment nor damages a file already there.
    """
    with session(machine) as client:
        sftp = client.open_sftp()
        remote = _sftp_path(src)
        try:
            mode = sftp.stat(remote).st_mode or 0
        except OSError as exc:
            raise RemoteError(
                f"remote pull: cannot stat {src!r} on {machine.name!r} ({exc}). "
                "Check the path exists and is readable by this routine's SSH user.") from exc
        if stat.S_ISDIR(mode):
            raise RemoteError(
                f"remote pull: {src!r} on {machine.name!r} is a DIRECTORY, and pull fetches one "
                "FILE. Name a file inside it, or tar it on the box first — e.g. "
                f"`gu remote exec {machine.name} --command \"tar czf /tmp/x.tgz -C {src} .\"` "
                f"then `gu remote pull {machine.name} --src /tmp/x.tgz --dest ./x.tgz`.")
        dest = resolve_pull_dest(src, dest)
        tmp = f"{dest}.part-{os.getpid()}"
        try:
            sftp.get(remote, tmp)
            size = os.path.getsize(tmp)
            os.replace(tmp, dest)
        except BaseException:
            with suppress(OSError):
                os.unlink(tmp)
            raise
    return {"command": "pull", "machine": machine.name, "src": src, "dest": dest,
            "bytes": size, "ok": True}


def cmd_scan_host(host: str, port: int) -> dict[str, Any]:
    """The host key a server offers, for pinning: the one verb that verifies none. Each key type
    needs a connection of its own, but a host that cannot be dialed fails at once.
    """
    for keytype in SCANNED_KEY_TYPES:
        try:
            sock = socket.create_connection((host, port), timeout=15)
        except OSError as exc:
            raise RemoteError(f"could not reach {host}:{port}: {exc}") from exc
        if line := _offered_key(sock, keytype):
            return {"command": "scan-host", "host": host, "port": port, "host_key": line}
    raise RemoteError(
        f"{host}:{port} answered, but offered no host key this util can pin. "
        f"Asked for, in order: {', '.join(SCANNED_KEY_TYPES)}. "
        "The host is REACHABLE (the TCP connect succeeded) — this is an algorithm "
        "mismatch, not an unreachable machine: check the server's HostKeyAlgorithms "
        "and that it has a host key of one of these types")


def _offered_key(sock: socket.socket, keytype: str) -> str:
    """The server's host key of ONE type, as "type base64", or "" when it has none (or this
    paramiko cannot ask for the type, a ValueError). Closes the socket.
    """
    import paramiko

    transport = None
    try:
        transport = paramiko.Transport(sock)
        transport.get_security_options().key_types = (keytype,)
        transport.start_client(timeout=15)
        key = transport.get_remote_server_key()
        return f"{key.get_name()} {key.get_base64()}"
    except (OSError, EOFError, ValueError, paramiko.SSHException):
        return ""
    finally:
        if transport is not None:
            transport.close()
        else:
            sock.close()


def cmd_pubkey(machine: Machine) -> dict[str, Any]:
    """The public half of the key `connect` presents, for installing on a box that stopped
    accepting it. Offline, and no private material goes further than `load_key`.
    """
    if not machine.key.strip():
        raise RemoteError(f"machine {machine.name!r} has no private key available — set its "
                          "key_var secret in Settings → Secrets")
    pkey = load_key(machine.key)
    return authorized_key(machine, pkey.get_name(), pkey.get_base64(), bits=pkey.get_bits())


def authorized_key(machine: Machine, keytype: str, b64: str, *,
                   bits: int | None = None) -> dict[str, Any]:
    """`pubkey`'s payload from the public half alone: the `authorized_keys` line, its OpenSSH
    fingerprint, and both files the line may belong in. A box set up with
    deploy/setup-remote-agent-user.sh reads only the root-owned one.
    """
    name, user, host = machine.name, machine.user, machine.host
    who = user or "USER"
    line = f"{keytype} {b64} rsched-{name}"
    fingerprint = "SHA256:" + base64.b64encode(
        hashlib.sha256(base64.b64decode(b64)).digest()).decode().rstrip("=")
    return {
        "command": "pubkey",
        "machine": name,
        "user": user,
        "host": host,
        "port": machine.port,
        "key_type": keytype,
        "bits": bits,
        "fingerprint": fingerprint,
        "authorized_keys_line": line,
        "install_hint": (
            f"On {host or 'the box'}, as root, append the line to the file sshd reads {who}'s "
            f"keys from — `sshd -T -C user={who},host=localhost,addr=127.0.0.1 | grep -i "
            f"authorizedkeysfile` names it.\n"
            f"A box set up with deploy/setup-remote-agent-user.sh reads ONLY the root-owned "
            f"/etc/ssh/authorized_keys/{who}:\n"
            f"  echo '{line}' >> /etc/ssh/authorized_keys/{who}\n"
            f"Anywhere else it is the user's own file:\n"
            f"  install -d -m 700 ~{who}/.ssh\n"
            f"  echo '{line}' >> ~{who}/.ssh/authorized_keys\n"
            f"  chmod 600 ~{who}/.ssh/authorized_keys && chown -R {who}: ~{who}/.ssh\n"
            f"Then verify from the scheduler with: gu remote test {name}"),
        "note": ("This is the PUBLIC half only — safe to paste anywhere. Compare `fingerprint` "
                 "with `ssh-keygen -lf <that file>` on the box to see whether the right key is "
                 "already installed."),
    }


def cmd_test(machine: Machine) -> dict[str, Any]:
    code, _out, _err = ask(machine, "true", timeout=15)
    return {"command": "test", "machine": machine.name, "ok": code == 0,
            "host": machine.host, "user": machine.user, "port": machine.port}


# ------------------------------------------------------------------------------ the command line --

def exit_code(payload: dict[str, Any]) -> int:
    """1 for a payload carrying an error, the command's own code for `exec`, else 0."""
    if "error" in payload:
        return 1
    return payload["exit"] if payload["command"] == "exec" else 0


def emit(payload: dict[str, Any], *, as_json: bool) -> None:
    """Print a payload: JSON when asked, or for a verb with no readable form of its own."""
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    cmd = payload.get("command")
    if cmd == "list":
        for m in payload["machines"]:
            flag = "" if m["ready"] else "  [not ready — scan host key / set key]"
            desc = f" — {m['description']}" if m["description"] else ""
            print(f"- {m['name']} ({m['user']}@{m['host']}:{m['port']}){desc}{flag}")
        if not payload["machines"]:
            print("(no machines bound to this routine)")
    elif cmd == "exec":
        if payload["stdout"]:
            print(payload["stdout"])
        if payload["stderr"]:
            print(payload["stderr"], file=sys.stderr)
        print(f"[exit {payload['exit']}]", file=sys.stderr)
    elif cmd == "queue":
        for i, t in enumerate(payload["tickets"], 1):
            est = f", ~{t['est_min']}min" if t.get("est_min") else ""
            print(f"{i}. {t['holder']} — {t['job']} [{t['state']}] "
                  f"submitted {t['submitted']}{est}")
        if not payload["tickets"]:
            print("(no jobs queued)" if payload.get("exclusive")
                  else "(this machine is not exclusive — its jobs are not queued)")
    elif cmd == "logs":
        print(f"--- stdout ---\n{payload['stdout']}\n--- stderr ---\n{payload['stderr']}")
    else:
        print(json.dumps(payload, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    # --json is on a shared PARENT so it is accepted after the verb, where callers write it. The
    # verb's dest is `op`: `exec` and `submit` own `--command`, whose dest would overwrite it.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="structured JSON on stdout")
    p = argparse.ArgumentParser(prog="gu remote",
                                description="Act on a bound remote machine (SSH).")
    p.add_argument("--selftest", action="store_true")
    sub = p.add_subparsers(dest="op")

    def leaf(name: str, **kw: Any) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, parents=[common], **kw)
        if name not in ("list", "scan-host"):
            sp.add_argument("machine", help="a machine name (see `gu remote list`)")
        return sp

    leaf("list", help="machines this routine can reach")
    sp = leaf("exec", aliases=["run"], help="run a command and wait")
    sp.add_argument("--command", required=True)
    sp.add_argument("--timeout", type=int, default=default_exec_timeout(),
                    help="SSH I/O deadline in seconds (defaults to this call's own action "
                         "timeout_s, less a margin, so the timeout is REPORTED with its "
                         "partial output instead of the util being killed)")
    sp.add_argument("--cwd", default="")
    sp = leaf("submit", help="start a detached job")
    sp.add_argument("--command", required=True)
    sp.add_argument("--cwd", default="")
    sp.add_argument("--notify-webhook", default="", dest="webhook")
    sp.add_argument("--deadline-hours", type=float, default=DEFAULT_DEADLINE_H, dest="deadline_h",
                    help="wall-clock allowance on an exclusive machine (default 6): past it the "
                         "job is killed and its queue ticket dropped. Elsewhere it is only reported")
    sp.add_argument("--est-minutes", type=int, default=0, dest="est_min",
                    help="how long you expect the job to take - shown to whoever is waiting")
    sp = leaf("queue", help="an exclusive machine's job queue")
    sp.add_argument("--cancel", default="", dest="cancel_job", metavar="JOBID",
                    help="drop a ticket (terminating its job if it is already running)")
    for name in ("status", "logs", "cancel"):
        sp = leaf(name)
        sp.add_argument("--job", required=True)
        if name == "logs":
            sp.add_argument("--tail", type=int, default=8000,
                            help="max BYTES per stream (default 8000)")
            sp.add_argument("--tail-lines", type=int, default=0, dest="tail_lines",
                            help="last N LINES per stream instead of bytes")
    for name in ("push", "pull"):
        sp = leaf(name, help="upload/download a file (SFTP)")
        sp.add_argument("--src", required=True)
        sp.add_argument("--dest", required=True)
    sp = leaf("scan-host", help="read a host's public key (for pinning)")
    sp.add_argument("host")
    sp.add_argument("--port", type=int, default=22)
    leaf("pubkey", help="the PUBLIC key this routine presents to a machine (to install it)")
    leaf("test", help="connect + run true")
    return p


def dispatch(args: argparse.Namespace, machines: dict[str, Machine]) -> dict[str, Any]:
    """Run the verb the command line names."""
    if args.op == "list":
        return cmd_list(machines)
    if args.op == "scan-host":
        return cmd_scan_host(args.host, args.port)
    machine = pick(machines, args.machine)
    match args.op:
        case "exec" | "run":         # argparse hands the alias on as it was typed
            return cmd_exec(machine, args.command, args.timeout, args.cwd)
        case "submit":
            return cmd_submit(machine, args.command, args.cwd, args.webhook,
                              deadline_h=args.deadline_h, est_min=args.est_min)
        case "status":
            return cmd_status(machine, args.job)
        case "logs":
            return cmd_logs(machine, args.job, args.tail, args.tail_lines)
        case "cancel":
            return cmd_cancel(machine, args.job)
        case "queue":
            return cmd_queue(machine, args.cancel_job)
        case "push":
            return cmd_push(machine, args.src, args.dest)
        case "pull":
            return cmd_pull(machine, args.src, args.dest)
        case "pubkey":
            return cmd_pubkey(machine)
        case "test":
            return cmd_test(machine)
    raise AssertionError(f"no handler for the verb {args.op!r}")


def selftest() -> int:
    """A smoke test of what runs without a machine: the binding, the shipped shell and the on-box
    queue script, each really executed. The behaviour is pinned by the repo's
    tests/seeds/test_remote_util.py and tests/seeds/test_remote_jobs.py.
    """
    assert hostkey_lines("h", 2222, "ssh-ed25519 AAAA c") == ["[h]:2222 ssh-ed25519 AAAA"]
    os.environ["RSCHED_MACHINES"] = '[{"name":"g","host":"h"},{"host":"nameless"}]'
    os.environ["RSCHED_MACHINE_KEYS"] = '{"g":"PEM"}'
    assert load_machines() == {"g": Machine(name="g", host="h", key="PEM")}, load_machines()
    assert build_parser().parse_args(["run", "g", "--command", "true"]).op == "run"
    assert "gu remote scan-host HOST" in USAGE, USAGE
    assert "rsa-sha2-512" in SCANNED_KEY_TYPES, "the name an RSA-only host answers to"
    try:
        cmd_submit(Machine(name="g"), "true", "", "", deadline_h=0)
    except RemoteError as exc:
        assert "must be positive" in str(exc), exc
    else:
        raise AssertionError("a deadline that can never be met must be refused")
    assert decode_status("exit=3") == {"state": "done", "exit": 3}
    assert decode_status("queued") == {"state": "queued", "exit": None, "started": False}
    with tempfile.TemporaryDirectory() as home:
        def sh(command: str) -> str:
            return subprocess.run(["bash", "-c", command], check=True, text=True, timeout=60,
                                  capture_output=True, env={**os.environ, "HOME": home}).stdout

        os.makedirs(os.path.join(home, "my data"))
        sh('cd "$HOME"\n' + build_job_script("pwd; exit 3", "j", "~/my data", ""))
        with open(os.path.join(home, "exit"), encoding="utf-8") as fh:
            assert fh.read() == "3\n", "the job's own exit code is kept"
        queue = os.path.join(home, QUEUE_DIR)
        os.makedirs(os.path.join(queue, "tickets"))
        now = datetime.now(timezone.utc)
        for age, (holder, job) in enumerate((("b", "b1"), ("a", "a2"), ("a", "a1"))):
            stamp = (now - timedelta(seconds=age)).isoformat()
            with open(os.path.join(queue, "tickets", ticket_name(holder, job, stamp)), "w",
                      encoding="utf-8") as fh:
                json.dump({"holder": holder, "job": job, "submitted": stamp}, fh)
        with open(os.path.join(queue, "queue.py"), "w", encoding="utf-8") as fh:
            fh.write(QUEUE_SCRIPT)
        listed = subprocess.run([sys.executable, os.path.join(queue, "queue.py"), "list"],
                                check=True, capture_output=True, text=True, timeout=60).stdout
        assert [t["job"] for t in json.loads(listed)] == ["a1", "b1", "a2"], listed
    print("selftest: ok", file=sys.stderr)
    return 0


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    if not args.op:
        # not parser.error(): its generated usage line names no verb
        print(f"{USAGE}\nerror: a command is required (list | exec [alias: run] | submit | "
              "status | logs | cancel | queue | push | pull | scan-host | pubkey | test)",
              file=sys.stderr)
        return 2
    try:
        payload = dispatch(args, load_machines())
    except RemoteError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:     # whatever paramiko or a socket raises: a line, not a traceback
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if "error" in payload:
        print(payload["error"], file=sys.stderr)
    emit(payload, as_json=args.json)
    return exit_code(payload)


if __name__ == "__main__":
    sys.exit(main())
