"""A routine's own SCRIPTS — `scripts/<name>.py` inside its directory: tooling for the steps of
its recipe that need no judgment, never a second interpreter of the task.

A script runs in the run's own jail (the roots its file actions honour) and is handed only what
its docstring header declares: `secrets:` (the exposure gate applies as for a util), `net:`,
`calls:` — the library utils it may exec, whose own declarations fold into its one jail and one
env — and `uses:`, the scheduler's own API (`scriptapi`). It has no model channel and cannot ask
the user; both belong to the recipe.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from rsched.sandbox import landlock, sandbox
from rsched.sandbox.machine.place import SCREEN_UTIL
from rsched.sandbox.refusal import SandboxRefusal
from rsched.utils import calltree, library
from rsched.utils.header import GU_CALL_RE, parse_header

from . import childenv, process, scriptapi, scriptenv

SCRIPT_TIMEOUT_S = 300

#: A script's name: kebab-case like a util, or the snake_case a Python author writes. Dots and
#: path separators are refused because the name is interpolated into `scripts/<name>.py`.
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def scripts_dir(routine_dir: Path) -> Path:
    return routine_dir / "scripts"


def script_path(routine_dir: Path, name: str) -> Path:
    return scripts_dir(routine_dir) / f"{name}.py"


def exists(routine_dir: Path, name: str) -> bool:
    return bool(NAME_RE.match(name)) and script_path(routine_dir, name).is_file()


def list_scripts(routine_dir: Path) -> list[dict]:
    """The routine's script catalog: `{name, summary, usage, uses}` per script, from its header. A
    script whose header cannot be read still lists, with all three empty.
    """
    d = scripts_dir(routine_dir)
    out: list[dict] = []
    for p in sorted(d.glob("*.py")) if d.is_dir() else []:
        try:
            header = parse_header(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):   # a broken script must not hide its siblings
            header = {"summary": "", "usage": "", "uses": []}
        out.append({"name": p.stem, "summary": header.get("summary", ""),
                    "usage": header.get("usage", ""), "uses": header.get("uses", [])})
    return out


def _header(routine_dir: Path, name: str) -> dict | None:
    try:
        return parse_header(
            script_path(routine_dir, name).read_text(encoding="utf-8"))
    except OSError:
        return None


def usage(routine_dir: Path, name: str) -> str:
    """The script's declared `usage:` block — what a failed call is shown; "" when none."""
    return str((_header(routine_dir, name) or {}).get("usage") or "")


def declared_calls(routine_dir: Path, name: str) -> list[str]:
    """The library utils this script's `calls:` line names — what earns it `gu` on PATH."""
    header = _header(routine_dir, name)
    return list(header["calls"]) if header else []


def needs(routine_dir: Path, name: str,
          libraries_home: Path) -> tuple[set[str], bool, set[str]]:
    """`(declared secrets, net outbound?, the optional subset)` for one script, resolved over
    the `calls:` utils its header names and each one's own call tree.

    Optionality follows a util's rule (`calltree.util_needs`): a `?` on the script's own line
    wins, while among the utils it calls one required declaration makes the name required.
    """
    header = _header(routine_dir, name)
    return (set(), False, set()) if header is None else _needs(header, libraries_home)


def _needs(header: dict, libraries_home: Path) -> tuple[set[str], bool, set[str]]:
    declared = {s.upper() for s in header["secrets"]}
    own_optional = {s.upper() for s in header["optional_secrets"]}
    required = declared - own_optional
    net = header["net"] == "outbound"
    for callee in header["calls"]:
        callee_needs = calltree.util_needs(libraries_home, callee)
        declared |= callee_needs.secrets
        required |= callee_needs.secrets - callee_needs.optional
        net = net or callee_needs.net
    return declared, net, declared - (required - own_optional)


def callee_fs_paths(routine_dir: Path, name: str,
                    libraries_home: Path) -> tuple[tuple[str, str], ...]:
    """The private stores the utils on this script's `calls:` line declare, in the shape
    `sandbox.wrap` takes.

    A script's jail takes the run's granted roots wholesale, and `wrap` subtracts every util's
    private store from that mount; a util called directly gets its own store back by name, so a
    script that execs the same util through `gu` must name it too.
    """
    header = _header(routine_dir, name)
    return () if header is None else _callee_fs_paths(header, libraries_home)


def _callee_fs_paths(header: dict, libraries_home: Path) -> tuple[tuple[str, str], ...]:
    out: list[tuple[str, str]] = []
    for callee in header["calls"]:
        for pair in calltree.util_needs(libraries_home, callee).fs_paths:
            if pair not in out:
                out.append(pair)
    return tuple(out)


def _drives_the_screen(header: dict, libraries_home: Path) -> bool:
    """Does a util on the `calls:` line reach the one that drives the routine's screen?"""
    return any(SCREEN_UTIL in calltree.util_needs(libraries_home, callee).tree
               for callee in header["calls"])


def call_problems(routine_dir: Path, name: str, libraries_home: Path) -> list[str]:
    """The two ways a script's util access is declared wrong, each leaving it to run WITHOUT the
    access it needs: it execs `gu <util>` its `calls:` line never names, or it declares a util
    the library does not have. Refused at the declaration, where the cause is still visible.
    """
    header = _header(routine_dir, name)
    if header is None:
        return []
    src = script_path(routine_dir, name).read_text(encoding="utf-8")
    declared = set(header["calls"])
    problems = []
    if undeclared := sorted(set(GU_CALL_RE.findall(src)) - declared):
        problems.append("execs util(s) the docstring's 'calls:' line does not name: "
                        + ", ".join(undeclared))
    if unknown := sorted(c for c in declared
                         if not library.exists(libraries_home, c)):
        problems.append("declares util(s) the library does not have: " + ", ".join(unknown))
    return problems


_PEP723_BLOCK = re.compile(r"^# /// script\s*$(.*?)^# ///\s*$", re.MULTILINE | re.DOTALL)
_ENGINE_KEYS_IN_BLOCK = re.compile(
    r"^#\s*(secrets|optional_secrets|net|calls|uses|informational-exits)\s*=", re.MULTILINE)


def misdeclared(routine_dir: Path, name: str) -> list[str]:
    """Engine-header keys written INSIDE the PEP 723 metadata block (`# secrets = [...]`), where
    the engine never reads them: the declaration would silently yield no secret and no network,
    so the script action refuses such a script and teaches the docstring form.
    """
    try:
        text = script_path(routine_dir, name).read_text(encoding="utf-8")
    except OSError:
        return []
    m = _PEP723_BLOCK.search(text)
    if not m:
        return []
    return sorted(set(_ENGINE_KEYS_IN_BLOCK.findall(m.group(1))))


def run_script(routine_dir: Path, name: str, args: list[str], *,
               policy: sandbox.SandboxPolicy, libraries_home: Path,
               env_secrets: dict[str, str] | None = None,
               timeout: int = SCRIPT_TIMEOUT_S,
               aborted: Callable[[], bool] | None = None,
               cancelled: Callable[[], bool] | None = None,
               seal_dir: Path | None = None) -> tuple[int, str, str]:
    """Run script `name` of the routine at `routine_dir`, in that directory; returns
    `(exit, out, err)`.

    `env_secrets` are injected whole — the caller filters to the declared and granted names.
    `aborted` ends the script, and the venv build before it, with the run; `cancelled` reaches
    the script only, since a cancelled build would leave the same action to cancel again.
    `seal_dir` is the routine whose `routine.yaml` is watched when the script lives elsewhere
    (a job's workspace holds scripts of its own but no config).
    """
    if not exists(routine_dir, name):
        have = ", ".join(p["name"] for p in list_scripts(routine_dir)) or "(none yet)"
        return 2, "", f"no script {name!r} (available: {have})"
    header = _header(routine_dir, name)
    calls = header is not None and bool(header["calls"])
    net = header is not None and _needs(header, libraries_home)[1]
    stores = () if header is None else _callee_fs_paths(header, libraries_home)
    screen = header is not None and _drives_the_screen(header, libraries_home)
    if problem := scriptenv.ensure_env(routine_dir, name, policy=policy,
                                       libraries_home=libraries_home, fs_paths=stores,
                                       aborted=aborted, screen=screen):
        # A build the run's abort ended reports the abort's code, as the script itself would.
        stopped = aborted is not None and aborted()
        return (process.ABORT_EXIT if stopped else 2), "", problem
    env_secrets = dict(env_secrets or {})
    env = childenv.scoped_env(set(env_secrets), env_secrets)
    # The `calls:` line folded the named utils' secrets and network into the env and the jail,
    # so it is also what earns the library handle; a script declaring none gets no handle.
    if calls:
        childenv.add_library_handle(env, libraries_home)
    else:
        env.pop(childenv.LIBRARY_VAR, None)
    env[childenv.DEADLINE_VAR] = str(timeout)
    api = header is not None and scriptapi.wants_api(header)
    path = script_path(routine_dir, name)
    program = scriptapi.start(path, env) if api else [str(path)]
    with policy.command():
        try:
            cmd = sandbox.wrap(
                [str(scriptenv.interpreter(routine_dir, name)), *program, *[str(a) for a in args]],
                policy=policy, libraries_home=libraries_home,
                net=net, fs_roots=True, fs_paths=stores, engine_api=api, screen=screen)
        except SandboxRefusal as exc:
            return landlock.EXIT_NOT_COMPOSED, "", f"{landlock.REFUSED}{exc}"
        res = process.run_jailed(cmd, env=env, cwd=routine_dir, timeout=timeout,
                                 label=f"script {name!r}", config_seal=seal_dir or routine_dir,
                                 aborted=aborted, cancelled=cancelled, secrets=env_secrets)
    note = "" if calls else _gu_note(path, res.exit_code, res.stderr)
    if not api:
        note += scriptapi.missing_note(path, res.exit_code, res.stderr)
    return res.exit_code, res.stdout, res.stderr + note


#: The two ways a script without the library handle fails on `gu`, neither of which says why:
#: `gu` is not on PATH at all, or an inherited PATH finds it and the dispatcher, with no library
#: home folded in, reports a missing default home — which reads as a broken install.
_GU_ABSENT = re.compile(r"(FileNotFoundError|No such file or directory|command not found)"
                        r"[^\n]*\bgu\b|\bgu\b: (command )?not found"
                        r"|\bgu: library home\b[^\n]*does not exist")


def _gu_note(script: Path, code: int, err: str) -> str:
    """Why `gu` was unreachable, for a script without a `calls:` line whose failure hit its
    absence; "" otherwise. It names THE FILE WHOSE HEADER WAS READ: when one script execs
    another, the header that counts is the one the engine ran, not the one that calls the util.
    """
    if code == 0 or not _GU_ABSENT.search(err or ""):
        return ""
    return (f"\n[engine] This script has no util-library handle because the header the engine "
            f"read — the docstring of {script} — carries no `calls:` "
            "line. That declaration is what earns the handle (and folds each named util's "
            "secrets and network into the jail), so `gu` is either absent from PATH or resolves "
            "with no library home — the message above is NOT a broken install. If the util call "
            "lives in a script this one execs, it is THIS file's header that must name it: add "
            "e.g.\n    calls: tts\nand rerun.")
