"""The machine catalog's entry: an SSH-reachable host a routine may act on.

Operator-only instance config (`machines:` in config.yaml). A routine binds a machine by NAME
and never creates one, and key MATERIAL never lives here: `key_var` names the secrets-store
key holding the private key. See docs/remote-machines.md.
"""

from __future__ import annotations

from pydantic import Field

from .lenient import BlankableStr, ConfigModel


class MachineConfig(ConfigModel):
    """One catalog machine (a GPU box, a build server)."""

    name: str = ""          # filled from the `machines:` mapping key
    host: str               # hostname or IP the run connects to
    user: str               # ssh login user
    port: int = Field(22, ge=1, le=65535)
    key_var: BlankableStr = ""      # secrets-store key NAME holding the private key (PEM)
    # The server's PUBLIC host key line ("ssh-ed25519 AAAA…"), verified strictly at connect —
    # no trust-on-first-use in a headless run, so empty means the `remote` util refuses to
    # connect. Several lines (one per algorithm) may be newline-joined.
    host_key: BlankableStr = ""
    # A remote directory to mount (sshfs) at <routine>/mnt/<name>/ while the machine is
    # bound, so local filesystem utils read and write remote files. Empty = no mount.
    share: BlankableStr = ""
    # The remote dir detached jobs and their queue tickets live under, as `.rsched-jobs/`;
    # empty = the login $HOME. `remote exec` does not use it.
    workdir: BlankableStr = ""
    # ONE JOB AT A TIME: `remote submit` takes a queue ticket and the box runs the jobs in
    # fair-share order, each under a mandatory deadline; the submitting run is never blocked
    # (rsched/machines/jobqueue.py). Cooperative: a human on the box bypasses it.
    exclusive: bool = False
    description: BlankableStr = ""   # one-line human summary, shown to the model
    tags: list[str] = Field(default_factory=list)
