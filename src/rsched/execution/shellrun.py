"""RUNNING one ad-hoc shell command — the `shell` action's subprocess.

The jail is the run's granted roots wholesale with the network open (`fs_roots=True`,
`net=True`): the run's grants alone bound what a command can reach. Secrets: NONE — the store
is scrubbed wholesale, and a command that needs a credential is a util with a `secrets:` line.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TypedDict

from rsched.sandbox import landlock, sandbox
from rsched.sandbox.refusal import SandboxRefusal

from . import childenv, process

SHELL_DEFAULT_TIMEOUT_S = 120


class ShellResult(TypedDict):
    """One command's outcome. The three endings are separate flags because each calls for a
    different next move; `truncated` says the capture of either stream lost something.
    """

    exit: int
    stdout: str
    stderr: str
    truncated: bool
    timed_out: bool
    aborted: bool
    cancelled: bool


def _refused(why: str) -> ShellResult:
    return {"exit": 2, "stdout": "", "stderr": why, "truncated": False,
            "timed_out": False, "aborted": False, "cancelled": False}


def run_shell(command: str, *, policy: sandbox.SandboxPolicy, libraries_home: Path,
              cwd: Path, timeout: int = SHELL_DEFAULT_TIMEOUT_S,
              aborted: Callable[[], bool] | None = None,
              cancelled: Callable[[], bool] | None = None) -> ShellResult:
    """Run ONE command through `bash -c` inside the run's jail. Never raises for the command's
    own failure, which is data the run must see. `aborted` ends it with its run, `cancelled`
    ends this one command while the run carries on (`process.run_jailed`).

    The library is on PATH: the jail mounts it read-only for every callable kind, so hiding the
    name `gu` would cost legibility and withhold nothing.
    """
    if not command.strip():
        return _refused("empty command")
    env = childenv.scoped_env(set())
    childenv.add_library_handle(env, libraries_home)
    with policy.command():
        try:
            cmd = sandbox.wrap(["bash", "-c", command], policy=policy,
                               libraries_home=libraries_home, net=True, fs_roots=True, fs_paths=())
        except SandboxRefusal as exc:
            return _refused(f"{landlock.REFUSED}{exc}")
        res = process.run_jailed(cmd, env=env, cwd=cwd, timeout=timeout, label="the command",
                                 config_seal=policy.own_dir, aborted=aborted, cancelled=cancelled)
    return {"exit": res.exit_code,
            "stdout": res.stdout, "stderr": res.stderr,
            "truncated": res.stdout.capture_truncated or res.stderr.capture_truncated,
            "timed_out": res.timed_out, "aborted": res.aborted,
            "cancelled": res.cancelled}
