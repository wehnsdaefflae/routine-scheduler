"""Which INTERPRETER runs a routine's script, and the venv that holds its dependencies.

A script whose PEP 723 block declares no dependencies runs on the daemon's own interpreter:
there is nothing to install. One that declares any gets a persistent venv at
`<routine>/scripts/.venv`, built on first use and gitignored. The venv sits INSIDE `scripts/`
because the jail mounts the routine dir's existing children and can mount no entry that does
not exist yet — a new top-level `.venv` could never be created from inside it.
"""

from __future__ import annotations

import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

from rsched.core.paths import ensure_gitignored
from rsched.sandbox import sandbox

from . import childenv, process

#: The venv's path relative to the routine dir, and its `.gitignore` entry.
VENV_DIR = "scripts/.venv"
_INSTALL_TIMEOUT_S = 300


def venv_dir(routine_dir: Path) -> Path:
    return routine_dir / VENV_DIR


def venv_python(routine_dir: Path) -> Path:
    return venv_dir(routine_dir) / "bin" / "python"


def script_deps(routine_dir: Path, name: str) -> list[str]:
    """The script's PEP 723 `dependencies`. [] when the `# /// script` block is absent or
    unparseable — a missing dependency then fails visibly at exec.
    """
    try:
        text = (routine_dir / "scripts" / f"{name}.py").read_text(encoding="utf-8")
    except OSError:
        return []
    lines, taking = [], False
    for ln in text.splitlines():
        if ln.strip() == "# /// script":
            taking = True
            continue
        if ln.strip() == "# ///":
            break
        if taking:
            lines.append(ln.removeprefix("# ").removeprefix("#"))
    try:
        meta = tomllib.loads("\n".join(lines)) if lines else {}
    except tomllib.TOMLDecodeError:
        return []
    deps = meta.get("dependencies")
    return [str(d) for d in deps] if isinstance(deps, list) else []


def interpreter(routine_dir: Path, name: str) -> Path:
    """What runs this script: the daemon's own interpreter, or the routine's venv python when
    the script declares dependencies — which exists once `ensure_env` has run.

    It is invoked plainly, so the script's own directory stays first on `sys.path` and a
    sibling module in `scripts/` imports. A dependency-free script therefore sees the daemon's
    site-packages; declaring a dependency is the only way to pin one.
    """
    return venv_python(routine_dir) if script_deps(routine_dir, name) else Path(sys.executable)


def ensure_env(routine_dir: Path, name: str, *,
               policy: sandbox.SandboxPolicy, libraries_home: Path,
               fs_paths: tuple[tuple[str, str], ...] = (),
               aborted: Callable[[], bool] | None = None) -> str | None:
    """Create the venv if missing and install this script's dependencies into it (a fast no-op
    when satisfied). Returns an error line, or None — at once for a script declaring none.

    The install is a BUILD step: network-open inside the routine's jail, so a script declaring
    no network can still fetch its dependencies, and a failure surfaces here instead of as an
    unexplained import error. `aborted` ends it with its run, and the line returned is then the
    runner's own note. `fs_paths` are the private stores the script's declared utils claim
    (`scripts.callee_fs_paths`).
    """
    deps = script_deps(routine_dir, name)
    if not deps:
        return None
    # The run-end commit stages everything, and must not take the interpreter tree with it.
    ensure_gitignored(routine_dir, VENV_DIR, "the scripts venv (rebuilt on demand)")
    py = venv_python(routine_dir)
    steps: list[list[str]] = []
    if not py.exists():
        steps.append(["uv", "venv", str(venv_dir(routine_dir))])
    steps.append(["uv", "pip", "install", "--quiet", "--python", str(py), *deps])
    for step in steps:
        try:
            cmd = sandbox.wrap(step, policy=policy, libraries_home=libraries_home,
                               fs_roots=True, fs_paths=fs_paths, net=True)
        except sandbox.SandboxRefusal as exc:
            return str(exc)
        r = process.run_jailed(cmd, env=childenv.build_environ(), cwd=routine_dir,
                               timeout=_INSTALL_TIMEOUT_S, label=f"venv setup ({step[1]})",
                               aborted=aborted)
        if r.aborted:
            return r.stderr.strip()
        if r.timed_out:
            # The cap is fixed and separate from the action's timeout_s, so the message says
            # so: a caller would otherwise keep raising a knob that does not reach this build.
            return (f"venv setup failed ({step[1]}): dependency install exceeded the fixed "
                    f"{_INSTALL_TIMEOUT_S}s cap. That cap is not the action's timeout_s (which "
                    "bounds the script's runtime, not this build) and cannot be raised from a "
                    "recipe — use a lighter dependency, or offload heavy compute to a util or a "
                    "remote machine.")
        if r.returncode != 0:
            return (f"venv setup failed ({step[1]}): "
                    f"{(r.stderr or r.stdout).strip()[-400:]}")
    return None
