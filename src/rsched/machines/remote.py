"""The reserved `remote` util as the daemon and the engine call it for themselves.

The util owns every key-based SSH connection, so a question the scheduler has of a box — who
its login is, what its queue holds — is a `remote` call like a run's own, handed exactly the
env a routine bound to that machine receives and jailed with the run-less policy.
"""

from __future__ import annotations

from rsched.config import ServerConfig
from rsched.execution import utils_run
from rsched.sandbox import sandbox

from .bindings import machines_for_routine

#: The util's name in the library.
REMOTE_UTIL = "remote"


def call(server: ServerConfig, machine: str, args: list[str], *, timeout: int,
         secrets: dict[str, str] | None = None) -> tuple[int, str, str]:
    """Run `remote <args>` bound to `machine` alone; `(exit, stdout, stderr)`.

    The env comes from `machines_for_routine`, the one owner of both env-var shapes. `secrets`
    is the central store when a caller already loaded it. Raises what the runner raises
    (`OSError` when it cannot start).
    """
    env, _warnings = machines_for_routine([machine], server.machines, secrets=secrets)
    return utils_run.run_util(server.libraries_home, REMOTE_UTIL, args, timeout=timeout,
                              policy=sandbox.base_policy(server), extra_secrets=env)
