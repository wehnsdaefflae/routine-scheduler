"""Giving the scheduler a login on a machine — the Settings setup wizard's two halves.

The daemon generates the machine's key pair and keeps the private half in the Secrets store
under the machine's `key_var`; only the PUBLIC half leaves, as one shell line that installs it.
That line is either pasted on the box by the operator or run there by `run_with_password`, over
a one-time password login: the password reaches the system `ssh` only through an askpass helper
reading this process's environment — never disk, argv or a log — and is never offered to a
host other than the pinned one.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives.asymmetric.types import PrivateKeyTypes
from cryptography.hazmat.primitives.serialization.ssh import SSHPrivateKeyTypes

from rsched.core.paths import repo_root

from .hostkeys import known_hosts_lines

#: An account name the install commands may splice into a shell line unquoted.
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
#: Prepended to every installed key: a run needs exec and sftp, never forwarding.
KEY_OPTIONS = "no-agent-forwarding,no-X11-forwarding,no-port-forwarding"
#: Creates the restricted agent user; shipped inline so the box needs only bash and sudo.
SETUP_SCRIPT = "deploy/setup-remote-agent-user.sh"
#: The two install shapes: `account` adds the key to an existing account's own
#: `authorized_keys` (run AS that account); `agent` creates a restricted user (run by an admin).
MODES = ("account", "agent")

#: How long the password login may take, install command included.
TIMEOUT_S = 180
_PW_VAR = "RSCHED_BOOTSTRAP_PW"
_ASKPASS = f'#!/bin/sh\nprintf "%s\\n" "${_PW_VAR}"\n'
#: ssh's own words for a refused password, read so the operator is told what to do next.
_REFUSED = ("Permission denied", "Too many authentication failures")


# ── the login key ─────────────────────────────────────────────────────────────────────────

def key_var_for(name: str) -> str:
    """The Secrets-store key a machine's generated login key is stored under."""
    return re.sub(r"[^A-Z0-9_]", "_", name.upper()) + "_SSH_KEY"


def generate_key(name: str) -> tuple[str, str]:
    """A fresh unencrypted ed25519 pair: (OpenSSH private PEM, "type base64 comment")."""
    key = ed25519.Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                            serialization.NoEncryption()).decode()
    return pem, public_line(pem, name)


def public_line(pem: str, name: str) -> str:
    """The public half of a stored private key, commented `rsched-<name>`. Raises ValueError
    for a key that cannot be read (encrypted, truncated, an unsupported type).
    """
    buf = (pem if pem.endswith("\n") else pem + "\n").encode()
    # Whichever loader succeeds: the SSH union is not a subset of the PEM one (it carries
    # composite types), so the variable is annotated as both.
    key: PrivateKeyTypes | SSHPrivateKeyTypes
    try:
        key = serialization.load_ssh_private_key(buf, password=None)
    except (ValueError, TypeError, AssertionError):
        key = serialization.load_pem_private_key(buf, password=None)
    pub = key.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                        serialization.PublicFormat.OpenSSH).decode()
    return f"{pub} rsched-{name}"


def fingerprint(line: str) -> str:
    """OpenSSH's SHA256 fingerprint of a public key line — what `ssh-keygen -lf` prints."""
    blob = base64.b64decode(line.split()[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


# ── the install command ───────────────────────────────────────────────────────────────────

def authorized_line(pub: str) -> str:
    """The exact line the box gets: the key with forwarding switched off."""
    return f"{KEY_OPTIONS} {pub}"


def check_user(user: str, what: str = "user") -> str:
    """`user` if it is a plain account name; ValueError otherwise (it goes into a shell line)."""
    if not USER_RE.match(user):
        raise ValueError(f"{what} {user!r} is not a plain account name ([a-z_][a-z0-9_-]*)")
    return user


def account_command(pub: str) -> str:
    """Install the key for the account that RUNS this line, in its own authorized_keys. Adds
    the line only when that key is not there yet, so pasting it twice changes nothing.
    """
    blob = pub.split()[1]
    line = authorized_line(pub)
    return ("umask 077 && mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && "
            f"{{ grep -qF '{blob}' ~/.ssh/authorized_keys || "
            f"echo '{line}' >> ~/.ssh/authorized_keys; }} && "
            "echo 'rsched: key installed for '\"$(id -un)\"")


def agent_command(pub: str, user: str, coowner: str = "", *, sudo_stdin: bool = False) -> str:
    """Create (or update) the restricted user `user` and install the key for it, by running
    the shipped setup script as root. `sudo_stdin` reads sudo's password from stdin — the
    password path; a pasted line lets sudo ask at the terminal.
    """
    script = (repo_root() / SETUP_SCRIPT).read_bytes()
    env = [f"AGENT_USER={check_user(user)}", f"AGENT_PUBKEY='{authorized_line(pub)}'"]
    if coowner:
        env.append(f"AGENT_COOWNER={check_user(coowner, 'co-owner')}")
    sudo = "sudo -S -p ''" if sudo_stdin else "sudo"
    b64 = base64.b64encode(script).decode()
    return f'{sudo} env {' '.join(env)} bash -c "$(echo {b64} | base64 -d)"'


def install_command(mode: str, pub: str, user: str, coowner: str = "", *,
                    sudo_stdin: bool = False) -> str:
    """The one line that installs `pub` for `user` on the box, in `mode`."""
    if mode == "account":
        return account_command(pub)
    if mode == "agent":
        return agent_command(pub, user, coowner, sudo_stdin=sudo_stdin)
    raise ValueError(f"mode must be one of {MODES}")


# ── running it over a one-time password login ─────────────────────────────────────────────

def ssh_argv(host: str, port: int, user: str, known_hosts: Path, command: str) -> list[str]:
    """The ssh invocation: password auth only, the pinned host key only, no user config."""
    return ["ssh", "-F", "/dev/null", "-T", "-p", str(int(port)),
            "-o", "BatchMode=no", "-o", "PubkeyAuthentication=no",
            "-o", "PreferredAuthentications=keyboard-interactive,password",
            "-o", "NumberOfPasswordPrompts=1", "-o", "StrictHostKeyChecking=yes",
            "-o", f"UserKnownHostsFile={known_hosts}", "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
            f"{user}@{host}", command]


def run_with_password(host: str, port: int, host_key: str, user: str, password: str,
                      command: str, *, sudo: bool = False) -> dict:
    """Log in as `user` with `password` and run `command`: `{ok: True, output}` or
    `{ok: False, error}`, with `refused: True` when the box turned the password down.
    `sudo` also feeds the password on stdin, for the command's own `sudo -S`.
    """
    lines = known_hosts_lines(host, port, host_key)
    if not lines:
        return {"ok": False, "error": "the machine has no pinned host key — scan it first"}
    with tempfile.TemporaryDirectory(prefix="rsched-bootstrap-") as tmp:
        kh, askpass = Path(tmp) / "known_hosts", Path(tmp) / "askpass"
        kh.write_text("\n".join(lines) + "\n", encoding="utf-8")
        askpass.write_text(_ASKPASS, encoding="utf-8")
        askpass.chmod(0o700)
        env = {**os.environ, _PW_VAR: password, "SSH_ASKPASS": str(askpass),
               "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": os.environ.get("DISPLAY", ":0")}
        try:
            proc = subprocess.run(
                ssh_argv(host, port, user, kh, command), env=env, capture_output=True,
                input=(password + "\n") if sudo else "", text=True, timeout=TIMEOUT_S,
                check=False)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"no answer from {host} within {TIMEOUT_S}s"}
        except FileNotFoundError:
            return {"ok": False, "error": "no ssh client on the scheduler host"}
    out = proc.stdout + proc.stderr
    if password:
        out = out.replace(password, "•••")
    if proc.returncode == 0:
        return {"ok": True, "output": out.strip()[-4000:]}
    if proc.returncode == 255 and any(s in out for s in _REFUSED):
        return {"ok": False, "refused": True,
                "error": f"{user}@{host} refused the password (or the box allows key login "
                         "only) — use the copy command instead"}
    if "Host key verification failed" in out:
        return {"ok": False, "error": f"{host} presented a host key other than the pinned one — "
                                      "no password was sent; re-scan the host if it changed"}
    return {"ok": False, "error": out.strip()[-4000:] or f"ssh exited {proc.returncode}"}
