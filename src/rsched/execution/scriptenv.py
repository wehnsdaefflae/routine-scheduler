"""Which INTERPRETER runs a routine's script, and the venv that holds its dependencies.

A script whose PEP 723 block declares no dependencies runs on the daemon's own interpreter:
there is nothing to install. One that declares any gets a persistent venv at
`<routine>/scripts/.venv`, built on first use and gitignored. The venv sits INSIDE `scripts/`
because the jail mounts the routine dir's existing children and can mount no entry that does
not exist yet — a new top-level `.venv` could never be created from inside it.

A script that also uses the scheduler's API gets a venv of its own, `scripts/.venv-api`: on the
engine's Python version, with the engine's packages behind the script's own and every shared one
held to the engine's version, so a conflict is uv's error at the build and never a half-import.
"""

from __future__ import annotations

import importlib.metadata
import sys
import sysconfig
import tomllib
from collections.abc import Callable
from pathlib import Path

from rsched.core.paths import ensure_gitignored
from rsched.sandbox import sandbox
from rsched.sandbox.refusal import SandboxRefusal
from rsched.utils.header import parse_header

from . import childenv, exchange, process, scriptapi

#: The venv's path relative to the routine dir, and its `.gitignore` entry.
VENV_DIR = "scripts/.venv"
#: The same for the scripts that use the scheduler's API.
API_VENV_DIR = "scripts/.venv-api"
#: The file in that venv naming the engine's packages; Python reads every `.pth` at start.
_ENGINE_PTH = "rsched-engine.pth"
_INSTALL_TIMEOUT_S = 300


def venv_dir(routine_dir: Path) -> Path:
    return routine_dir / VENV_DIR


def venv_python(routine_dir: Path) -> Path:
    return _python_of(venv_dir(routine_dir))


def _python_of(venv: Path) -> Path:
    return venv / "bin" / "python"


def _source(routine_dir: Path, name: str) -> str:
    try:
        return (routine_dir / "scripts" / f"{name}.py").read_text(encoding="utf-8")
    except OSError:
        return ""


def uses_api(routine_dir: Path, name: str) -> bool:
    """Does the script's header declare the scheduler's API?"""
    return scriptapi.wants_api(parse_header(_source(routine_dir, name)))


def script_deps(routine_dir: Path, name: str) -> list[str]:
    """The script's PEP 723 `dependencies`. [] when the `# /// script` block is absent or
    unparseable — a missing dependency then fails visibly at exec.
    """
    text = _source(routine_dir, name)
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
    if not script_deps(routine_dir, name):
        return Path(sys.executable)
    return (_python_of(routine_dir / API_VENV_DIR) if uses_api(routine_dir, name)
            else venv_python(routine_dir))


def _engine_paths() -> str:
    """What the engine's own `sys.path` holds beyond the standard library, one folder a line."""
    folders = [sysconfig.get_path("purelib"), sysconfig.get_path("platlib"),
               str(sandbox.engine_package().parent)]
    return "\n".join(dict.fromkeys(folders)) + "\n"


def _engine_pins() -> str:
    """Every package of the engine at its installed version, as a uv constraints file."""
    pins = {dist.metadata["Name"]: dist.version for dist in importlib.metadata.distributions()}
    return "".join(f"{name}=={version}\n" for name, version in sorted(pins.items())
                   if name and name.lower() != "rsched")


def _api_venv_steps(venv: Path) -> list[list[str]]:
    """The commands that make `venv` an API venv of THIS engine; none when it is one already. An
    engine on another Python version, or in another place, rebuilds or re-points it.
    """
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    site = venv / "lib" / version / "site-packages"
    steps: list[list[str]] = []
    if not (site.is_dir() and _python_of(venv).exists()):
        steps.append(["uv", "venv", "--clear", "--python", sys.executable, str(venv)])
    pth, wanted = site / _ENGINE_PTH, _engine_paths()
    if steps or not pth.is_file() or pth.read_text(encoding="utf-8") != wanted:
        # Written from inside the jail: the routine owns this folder, and could have made the
        # path a link to somewhere only the engine may write.
        steps.append([sys.executable, "-c",
                      "import pathlib, sys; pathlib.Path(sys.argv[1]).write_text(sys.argv[2])",
                      str(pth), wanted])
    return steps


def ensure_env(routine_dir: Path, name: str, *,
               policy: sandbox.SandboxPolicy, libraries_home: Path,
               fs_paths: tuple[tuple[str, str], ...] = (),
               aborted: Callable[[], bool] | None = None, screen: bool = False) -> str | None:
    """Create the venv if missing and install this script's dependencies into it (a fast no-op
    when satisfied). Returns an error line, or None — at once for a script declaring none.

    The install is a BUILD step: network-open inside the routine's jail, so a script declaring
    no network can still fetch its dependencies, and a failure surfaces here instead of as an
    unexplained import error. `aborted` ends it with its run, and the line returned is then the
    runner's own note. `fs_paths` are the private stores the script's declared utils claim
    (`scripts.callee_fs_paths`), and `screen` says that one of them drives the routine's screen, so
    the script is built where it will run.
    """
    deps = script_deps(routine_dir, name)
    if not deps:
        return None
    api = uses_api(routine_dir, name)
    rel = API_VENV_DIR if api else VENV_DIR
    # The run-end commit stages everything, and must not take the interpreter tree with it.
    ensure_gitignored(routine_dir, rel, "the scripts venv (rebuilt on demand)")
    venv = routine_dir / rel
    install = ["uv", "pip", "install", "--quiet", "--python", str(_python_of(venv))]
    if not api:
        steps = [] if _python_of(venv).exists() else [["uv", "venv", str(venv)]]
        return _build([*steps, [*install, *deps]], routine_dir, policy=policy,
                      libraries_home=libraries_home, fs_paths=fs_paths, aborted=aborted,
                      screen=screen)
    with exchange.folder(routine_dir, "pins") as shared:
        pins = shared / "engine.txt"
        pins.write_text(_engine_pins(), encoding="utf-8")
        return _build([*_api_venv_steps(venv), [*install, "--constraint", str(pins), *deps]],
                      routine_dir, policy=policy, libraries_home=libraries_home,
                      fs_paths=fs_paths, aborted=aborted, screen=screen)


def _build(steps: list[list[str]], routine_dir: Path, *, policy: sandbox.SandboxPolicy,
           libraries_home: Path, fs_paths: tuple[tuple[str, str], ...],
           aborted: Callable[[], bool] | None, screen: bool) -> str | None:
    """Run the build's commands in the routine's jail, in order; the first failure's line."""
    for step in steps:
        with policy.command():
            try:
                cmd = sandbox.wrap(step, policy=policy, libraries_home=libraries_home,
                                   fs_roots=True, fs_paths=fs_paths, net=True, screen=screen)
            except SandboxRefusal as exc:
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
