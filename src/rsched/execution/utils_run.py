"""RUNNING a library util: `run_util` and the `--selftest` built on it.

A util runs under `uv run`, inside the Landlock jail the run's policy and the util's own `net:`
and `fs:` declarations describe, with only the secrets its call tree declares (`childenv`). A
call whose profile selects a micro-VM runs that same jailed command in a guest (`microvm`).
Installing its PEP 723 dependencies is a separate, network-open phase (`prewarm_script_deps`),
so a util that declares no network can still be built.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

from rsched.core.ids import is_slug
from rsched.sandbox import landlock, sandbox, sandboxprofile
from rsched.sandbox.microvm import microvm
from rsched.utils import calltree
from rsched.utils.catalog import list_utils
from rsched.utils.library import exists, util_dir

from . import childenv, process

#: The deadline of a util call that names none.
UTIL_DEFAULT_TIMEOUT_S = 300
_PREWARM_TIMEOUT_S = 180


def prewarm_script_deps(script: str, policy: sandbox.SandboxPolicy, home: Path, *,
                        aborted: Callable[[], bool] | None = None) -> None:
    """Resolve and install a PEP 723 script's dependencies with the network OPEN and the
    filesystem jailed as `policy` says. Best-effort: the outcome is discarded, because the run
    that follows reports the genuine error. `aborted` ends it with its run.
    """
    try:
        cmd = sandbox.wrap(["uv", "sync", "--script", script],
                           policy=policy, libraries_home=home, net=True,
                           fs_roots=False, fs_paths=())
    except sandbox.SandboxRefusal:
        return
    process.run_jailed(cmd, env=childenv.build_environ(), cwd=home, timeout=_PREWARM_TIMEOUT_S,
                       label="the dependency prewarm", aborted=aborted)


def run_util(home: Path, name: str, args: list[str], *, timeout: int = UTIL_DEFAULT_TIMEOUT_S,  # noqa: PLR0913 — keyword-only, each one axis of the ONE controlled runner (jail, env, clock, the two stops, the offline narrowing); a bundle would only relocate the list
             policy: sandbox.SandboxPolicy,
             extra_secrets: dict[str, str] | None = None,
             withhold_secrets: set[str] | None = None,
             cwd: Path | None = None,
             aborted: Callable[[], bool] | None = None,
             cancelled: Callable[[], bool] | None = None,
             offline: bool = False, authored: bool = False) -> tuple[int, str, str]:
    """Run util `name` of the library at `home` with `args`; returns `(exit, out, err)`.

    `policy` is the caller's jail, which the util's declarations narrow and never widen. `cwd`
    is a routine's own dir for a call made inside a run, so relative paths resolve as its file
    actions do; the library when unset. `aborted` ends the call with its run, `cancelled` this
    one call (`process.run_jailed`). `offline` denies TCP for one call whatever the call tree
    declares — the engine's, for an invocation that takes none of the networked paths.
    `authored` marks code the model just wrote, the micro-VM's second profile.
    """
    if not is_slug(name):
        return 2, "", f"invalid util name {name!r}"
    if not exists(home, name):
        return 2, "", f"no util named {name!r} (available: {[u['name'] for u in list_utils(home)]})"
    if not shutil.which("uv"):
        return 2, "", "uv is required to run utils but is not on PATH"
    env = childenv.util_env(home, name, extra_secrets, withhold_secrets, args)
    childenv.add_library_handle(env, home)
    env[childenv.DEADLINE_VAR] = str(timeout)
    needs = calltree.util_needs(home, name)
    net = needs.net and not offline
    script = str(util_dir(home, name) / "main.py")
    profile = (sandboxprofile.MODEL_AUTHORED_CODE if authored
               else sandboxprofile.profile_for_needs(needs))
    # A networked util installs inside its own `uv run`. One without the network cannot, and a
    # guest's cache is an overlay that forgets what it installed — both are prewarmed.
    if not net or (profile and policy.vm_isolation != "off"):
        prewarm_script_deps(script, policy, home, aborted=aborted)
    try:
        cmd = sandbox.wrap(["uv", "run", "--script", script, *args],
                           policy=policy, libraries_home=home, net=net,
                           fs_roots=needs.fs_roots, fs_paths=needs.fs_paths)
    except sandbox.SandboxRefusal as exc:
        return landlock.EXIT_NOT_COMPOSED, "", f"{landlock.REFUSED}{exc}"

    def go(command: list[str]) -> process.Jailed:
        return process.run_jailed(
            command, env=env, cwd=cwd or home, timeout=timeout, label=f"util {name!r}",
            config_seal=policy.own_dir, aborted=aborted, cancelled=cancelled,
            secrets=childenv.injected_secrets(env, extra_secrets))

    try:
        res = microvm.run(cmd, go, mode=policy.vm_isolation, profile=profile,
                          own_dir=policy.own_dir, env=env, cwd=cwd or home)
    except sandbox.SandboxRefusal as exc:
        return landlock.EXIT_NOT_COMPOSED, "", f"{landlock.REFUSED}{exc}"
    return res.exit_code, res.stdout, res.stderr


def selftest(home: Path, name: str, *, timeout: int = 120,
             policy: sandbox.SandboxPolicy,
             aborted: Callable[[], bool] | None = None) -> tuple[bool, str]:
    """Run util `name`'s `--selftest`; returns `(passed, output)`. A failure's output carries
    the exit code and BOTH streams, each labelled, so no diagnostic is lost to the other.
    """
    # `run_util` prewarms a util without the network itself; a networked one would install
    # inside the timed run, so it is prewarmed here and the timeout covers the selftest alone.
    if calltree.util_needs(home, name).net:
        prewarm_script_deps(str(util_dir(home, name) / "main.py"), policy, home,
                            aborted=aborted)
    code, out, err = run_util(home, name, ["--selftest"], timeout=timeout, policy=policy,
                              aborted=aborted, authored=True)
    if code == 0:
        return True, (err or out).strip()
    parts = [f"exit {code}"]
    if out.strip():
        parts.append(f"stdout:\n{out.strip()}")
    if err.strip():
        parts.append(f"stderr:\n{err.strip()}")
    return False, "\n".join(parts)
