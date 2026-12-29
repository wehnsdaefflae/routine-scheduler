"""RUNNING a library util: `run_util` and the `--selftest` built on it.

A util runs under `uv run`, inside the Landlock jail the run's policy and the util's own `net:`
and `fs:` declarations describe, with only the secrets its call tree declares (`childenv`). One
whose policy or call tree belongs in the virtual machine runs there whole, and never in the jail.
Installing its PEP 723 dependencies is a separate, network-open phase (`prewarm_script_deps`),
so a util that declares no network can still be built.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

from rsched.core.ids import is_slug
from rsched.sandbox import landlock, sandbox
from rsched.sandbox.machine.place import SCREEN_UTIL
from rsched.sandbox.refusal import SandboxRefusal
from rsched.utils import calltree
from rsched.utils.catalog import list_utils
from rsched.utils.library import exists, util_dir

from . import childenv, process

#: The deadline of a util call that names none.
UTIL_DEFAULT_TIMEOUT_S = 300
_PREWARM_TIMEOUT_S = 180


def prewarm_script_deps(script: str, policy: sandbox.SandboxPolicy, home: Path, *,
                        aborted: Callable[[], bool] | None = None,
                        screen: bool = False) -> None:
    """Resolve and install a PEP 723 script's dependencies with the network OPEN and the
    filesystem jailed as `policy` says, where the script itself will run (`screen`: it drives the
    routine's screen). Best-effort: the outcome is discarded, because the run that follows
    reports the genuine error. `aborted` ends it with its run.
    """
    with policy.command():
        try:
            cmd = sandbox.wrap(["uv", "sync", "--script", script],
                               policy=policy, libraries_home=home, net=True,
                               fs_roots=False, fs_paths=(), screen=screen)
        except SandboxRefusal:
            return
        process.run_jailed(cmd, env=childenv.build_environ(), cwd=home,
                           timeout=_PREWARM_TIMEOUT_S, label="the dependency prewarm",
                           aborted=aborted)


def net_for(home: Path, name: str, *, offline: bool = False) -> bool:
    """Does util `name` of the library at `home` get outbound network? Its own `net:` line and
    those of the whole `calls:` tree, less an `offline` narrowing for one call.

    One derivation, read twice: `run_util` composes the jail with it, and the call site tells
    the observation's `net_denied` note with it. A second reading of the header could say the
    network was denied on a call that in fact had it.
    """
    return calltree.util_needs(home, name).net and not offline


def run_util(home: Path, name: str, args: list[str], *, timeout: int = UTIL_DEFAULT_TIMEOUT_S,  # noqa: PLR0913 — keyword-only, each one axis of the ONE controlled runner (jail, env, clock, the two stops, the offline narrowing); a bundle would only relocate the list
             policy: sandbox.SandboxPolicy,
             extra_secrets: dict[str, str] | None = None,
             withhold_secrets: set[str] | None = None,
             cwd: Path | None = None,
             aborted: Callable[[], bool] | None = None,
             cancelled: Callable[[], bool] | None = None,
             offline: bool = False, stand_in: bool = False) -> tuple[int, str, str]:
    """Run util `name` of the library at `home` with `args`; returns `(exit, out, err)`.

    See `net_for` for the egress flag: the jail and the observation's `net_denied` note read it
    from there, so the note can never contradict the jail it describes.

    `policy` is the caller's jail, which the util's declarations narrow and never widen. `cwd`
    is a routine's own dir for a call made inside a run, so relative paths resolve as its file
    actions do; the library when unset. `aborted` ends the call with its run, `cancelled` this
    one call (`process.run_jailed`). `offline` denies TCP for one call whatever the call tree
    declares — the engine's, for an invocation that takes none of the networked paths.
    `stand_in` marks a selftest: it drives a stand-in, so it needs no routine that has a screen.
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
    net = net_for(home, name, offline=offline)
    script = str(util_dir(home, name) / "main.py")
    screen = SCREEN_UTIL in needs.tree and not stand_in
    # A networked util installs inside its own `uv run`; one without the network cannot.
    if not net:
        prewarm_script_deps(script, policy, home, aborted=aborted, screen=screen)

    with policy.command():
        try:
            cmd = sandbox.wrap(["uv", "run", "--script", script, *args],
                               policy=policy, libraries_home=home, net=net,
                               fs_roots=needs.fs_roots, fs_paths=needs.fs_paths, screen=screen)
        except SandboxRefusal as exc:
            return landlock.EXIT_NOT_COMPOSED, "", f"{landlock.REFUSED}{exc}"
        res = process.run_jailed(
            cmd, env=env, cwd=cwd or home, timeout=timeout, label=f"util {name!r}",
            config_seal=policy.own_dir, aborted=aborted, cancelled=cancelled,
            secrets=childenv.injected_secrets(env, extra_secrets))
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
                              aborted=aborted, stand_in=True)
    if code == 0:
        return True, (err or out).strip()
    parts = [f"exit {code}"]
    if out.strip():
        parts.append(f"stdout:\n{out.strip()}")
    if err.strip():
        parts.append(f"stderr:\n{err.strip()}")
    return False, "\n".join(parts)
