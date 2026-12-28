"""Gate PREPARATION: what runs in the gate's child process before any predicate executes.

`child_main` reads its request, answers from a built-in reason or the baseline when one
already decides, and otherwise builds a jail and execs into it: one jail for the declarative
checks (what the listed kinds need and nothing else, entered at `kit/run.py`), one for a
routine's own `scripts/admit.py` (built from that script's header). Both are STRICT whatever
the server's sandbox mode says: admission never degrades silently. The declarative checks are the
engine's own code and stay in the jail for every routine, so an idle fire wakes no machine.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from rsched.config import RoutineConfig, ServerConfig
from rsched.execution import childenv, scriptapi, scriptenv, scripts
from rsched.permissions import rundepth
from rsched.sandbox import ownseal, sandbox
from rsched.sandbox.machine.place import place_of
from rsched.sandbox.refusal import JailUnavailableError, SandboxRefusal
from rsched.secrets import store as secrets
from rsched.utils.header import parse_header

from . import GateError, admit_script, builtin, checks, next_gate
from .baseline import baseline_says_run
from .kit import ENTRY as KIT_ENTRY

#: What one child is asked: the declarative `checks`, the routine's own `script`, or only
#: whether `inbox` freight waits (the race guard asked after a skip).
Mode = Literal["checks", "script", "inbox"]

#: The environment a predicate may inherit from the daemon, beside the secrets injected for it.
_ENV_KEPT = frozenset({"HOME", "LANG", "LC_ALL", "TZ", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR"})


def request(cfg: RoutineConfig, server: ServerConfig, *, run_id: str, reason: str,
            mode: Mode) -> bytes:
    """What the daemon writes to `child_main`'s stdin: only the fields preparation needs. No
    model config, endpoint token or secret value crosses the pipe.
    """
    return json.dumps({
        "mode": mode,
        "routine": {**cfg.model_dump(mode="json", include={
            "slug", "dir", "grants", "fs_read_roots", "fs_write_roots",
            "run_gate", "capabilities", "isolation"}),
            # nested as the config file spells it, which is where the model reads the zone from
            "schedule": {"tz": cfg.tz}},
        "server": server.model_dump(
            mode="json", include={"libraries_home", "routines_home", "conversations_home",
                                  "background_home", "sandbox"}),
        "context": {"version": 1, "routine": cfg.slug, "run_id": run_id, "reason": reason},
    }).encode()


def _injectable(cfg: RoutineConfig, declared: set[str], optional: set[str]) -> dict[str, str]:
    """The secret values a gate may receive: declared AND (owned by the routine OR granted to
    it). A required secret that is neither is a configuration error, never a silent skip — a
    gate that cannot log in cannot know whether mail is waiting.
    """
    owned = secrets.load_routine_secrets(cfg.slug)
    central = secrets.load_secrets()
    granted = {k for k in declared if k in owned or cfg.grants.get(f"secret:{k}") is True}
    available = {**central, **owned}
    missing = declared - optional - (granted & available.keys())
    if missing:
        raise GateError("required gate secrets missing or unauthorized: "
                        + ", ".join(sorted(missing)))
    return {k: available[k] for k in granted & available.keys()}


def _scrubbed_env(injected: dict[str, str], declared: set[str]) -> dict[str, str]:
    """The predicate's environment: no credential, Python injection or util dispatcher is
    inherited from the daemon's own.
    """
    env = childenv.scoped_env(set(injected), injected, declared - set(injected))
    env = {k: v for k, v in env.items() if k in _ENV_KEPT or k in injected}
    env["PATH"] = "/usr/bin:/bin"
    return env


def _wrap(cmd: list[str], policy: sandbox.SandboxPolicy, server: ServerConfig, *,
          net: bool, fs_roots: bool, fs_paths: tuple = (), engine_api: bool = False) -> list[str]:
    try:
        return sandbox.wrap(cmd, policy=policy, libraries_home=server.libraries_home,
                            net=net, fs_roots=fs_roots, fs_paths=fs_paths,
                            engine_api=engine_api)
    except JailUnavailableError as exc:
        # Keep the capability diagnosis, not the util-mode fallback advice that follows it.
        diagnosis = str(exc).split(" — ", 1)[0]
        raise GateError(
            f"{diagnosis}. Admission requires working strict Landlock filesystem/network "
            "isolation; enable the required kernel/LSM support, use an intentional manual "
            "run (which bypasses admission), or explicitly disable run_gate. Changing "
            "server sandbox mode cannot relax admission isolation.") from None
    except SandboxRefusal as exc:
        raise GateError(str(exc)) from None


def prepare_script(cfg: RoutineConfig, server: ServerConfig) -> tuple[list[str], dict]:
    """`(cmd, env)`: the jail for the routine's own `scripts/admit.py`, built from its header — in
    the virtual machine for a routine whose commands run there, unlike the engine's own checks.
    """
    root = cfg.dir.resolve()
    path = scripts.script_path(root, admit_script.ADMIT).resolve(strict=True)
    if not path.is_relative_to(root / "scripts") or not path.is_file():
        raise GateError("scripts/admit.py must be a contained regular file")
    if path.stat().st_size > admit_script.MAX_SOURCE_BYTES:
        raise GateError("gate source exceeds 256 KiB")
    header = parse_header(path.read_text(encoding="utf-8"))
    # Preparation has nothing to report a list to, so the first problem ends it.
    if refusals := admit_script.header_problems(root, server.libraries_home):
        raise GateError(refusals[0])
    declared = {v.upper() for v in header["secrets"]}
    injected = _injectable(cfg, declared, {v.upper() for v in header["optional_secrets"]})
    python = sys.executable
    if scriptenv.script_deps(root, admit_script.ADMIT):
        py = scriptenv.interpreter(root, admit_script.ADMIT)
        if not py.is_file():
            raise GateError(
                f"gate deps need a preprovisioned {py.parents[1].relative_to(root)}; "
                "no admission-time installs")
        python = str(py)
    policy = sandbox.SandboxPolicy(
        mode="strict", own_dir=root,
        read_roots=(*cfg.fs_read_roots, *sandbox.shared_read_roots(server)),
        write_roots=tuple(cfg.fs_write_roots), homes=sandbox.run_homes(server),
        place=place_of(server, cfg))
    env = _scrubbed_env(injected, declared)
    api = scriptapi.wants_api(header)
    program = scriptapi.start(path, env) if api else [str(path)]
    # `-E -s`, NOT `-I`: the same environment and user-site isolation without `-I`'s implied
    # `-P`, which would keep the script's OWN directory off sys.path — and admit.py lives in
    # `scripts/` beside the modules it shares with its run.
    cmd = _wrap([python, "-E", "-s", *program], policy, server,
                net=header["net"] == "outbound",
                fs_roots=header["fs_roots"], fs_paths=tuple(header["fs_paths"]),
                engine_api=api)
    return cmd, env


def _within(path: Path, roots: list[Path]) -> bool:
    return any(path == r or path.is_relative_to(r) for r in roots)


def _own_reads(root: Path) -> list[Path]:
    """What a check may read of the routine's own directory: every child, and of `runs/` what
    the closed run-history depth allows. Passed as READ roots, never as the jail's own dir,
    which would mount the unsealed children writable: a check answers and changes nothing.
    """
    return [*ownseal.readable_children(root), *rundepth.readable(rundepth.default_scope(root))]


def prepare_checks(cfg: RoutineConfig, server: ServerConfig, context: dict,
                   current_run_id: str, *, admit: str = "", keep_going: bool = False,
                   asked: list[dict] | None = None,
                   source: dict | None = None) -> tuple[list[str], dict, str]:
    """`(cmd, env, early_run_reason)`: the jail for the declarative checks, with the context
    `kit/run.py` reads as its argument. A non-empty reason means the baseline already decides
    "run" and nothing needs to execute.

    The jail is exactly what the listed kinds need: the network only for a kind that uses it,
    the secrets the checks name (granted or owned), the folders and repositories they read —
    each already inside this routine's granted roots, so a check never reaches a path the
    routine itself could not — and, for `runs_since`, the fleet's run record. All of it is
    read-only, the routine's own directory included.

    `keep_going` (a routine that keeps jobs) asks the checks even when a reason already
    decided, carrying it — `admit`, or the baseline's — as the kit's `admit_reason`. `asked`
    are the checks this fire asks (the routine's when None) and `source` says whose they are;
    the kit echoes it, so gate.json records it.
    """
    asked = [c for c in (cfg.run_gate.checks if asked is None else asked)
             if c.get("kind") != "script"]
    base, why_run = baseline_says_run(cfg, current_run_id)
    if why_run and not keep_going:
        return [], {}, why_run
    admit = admit or why_run
    root = cfg.dir.resolve()
    granted = [Path(p).resolve() for p in (*cfg.fs_read_roots, *cfg.fs_write_roots)]
    reads: list[Path] = []
    for path in checks.paths_named(asked, root):
        resolved = path.resolve()
        if not (_within(resolved, granted) or _within(resolved, [root])):
            raise GateError(f"gate check reads {path}, which is outside this routine's "
                            "filesystem roots — grant the folder first")
        reads.append(resolved)
    if any(c.get("kind") == "runs_since" for c in asked):
        reads.append(server.routines_home / ".control" / "workflow-usage.jsonl")
    declared = checks.secrets_named(asked)
    injected = _injectable(cfg, declared, set())
    policy = sandbox.SandboxPolicy(
        mode="strict", read_roots=(KIT_ENTRY.parent, *_own_reads(root), *reads))
    # `now` on the ROUTINE's clock, the zone its schedule fires in: a check asking what day it
    # is reads the routine's calendar, which differs from the server's around midnight.
    ctx = {**context, "version": 2, "routine_dir": str(root),
           "routines_home": str(server.routines_home),
           "libraries_home": str(server.libraries_home),
           "now": datetime.now(ZoneInfo(cfg.tz)).isoformat(),
           "last_ok": base, "checks": [{**c, "id": str(c.get("id") or f"c{i + 1}")}
                                       for i, c in enumerate(asked)],
           **({"admit_reason": admit} if admit else {}), **({"source": source} if source else {})}
    cmd = _wrap([sys.executable, "-I", str(KIT_ENTRY), json.dumps(ctx)], policy, server,
                net=checks.needs_net(asked), fs_roots=True)
    return cmd, _scrubbed_env(injected, declared), ""


def _answer(decision: str, reason: str, **extra: object) -> None:
    sys.stdout.write(json.dumps({"version": 1, "decision": decision, "reason": reason, **extra}))


def _exec(cfg: RoutineConfig, cmd: list[str], env: dict) -> None:
    os.chdir(cfg.dir)
    os.execve(cmd[0], cmd, env)  # noqa: S606 — the jail command this module just built


def _checks_jail(cfg: RoutineConfig, server: ServerConfig, context: dict, *, admit: str,
                 keep_going: bool, asked: list[dict], source: dict) -> tuple[list[str], dict, str]:
    """`prepare_checks` for the checks this fire asks. A RUN-written gate naming an ungranted
    path or secret hands the fire back to the routine's own checks, the refusal recorded.
    """
    def jail(asked: list[dict], source: dict) -> tuple[list[str], dict, str]:
        return prepare_checks(cfg, server, context, context["run_id"], admit=admit,
                              keep_going=keep_going, asked=asked, source=source)
    try:
        return jail(asked, source)
    except GateError as exc:
        if source["kind"] != "run":
            raise
        return jail(list(cfg.run_gate.checks), {"kind": "routine", "rejected": str(exc)[:600]})


def child_main() -> None:
    """The gate child's entry. stdin is the daemon's private `request`, never predicate
    input; stdout is one answer, written here or by the predicate this process becomes.
    """
    try:
        payload = json.load(sys.stdin)
        cfg = RoutineConfig.model_validate(payload["routine"])
        server = ServerConfig.model_validate(payload["server"])
        mode: Mode = payload.get("mode") or "script"
        pending = builtin.pending_inbox(cfg.dir)
        if mode == "inbox":
            _answer("run" if pending else "skip", "pending inbox" if pending else "inbox empty")
            return
        context = payload["context"]
        # A Test asks the checks the operator is looking at, never a run-written gate.
        asked, source = (next_gate.compose(cfg) if context.get("reason") != "test"
                         else (list(cfg.run_gate.checks), {"kind": "routine"}))
        jobs_on = builtin.keeps_jobs(cfg)
        reason = builtin.reason(cfg, server, asked, inbox=pending, jobs_on=jobs_on)
        if reason and not (jobs_on and mode == "checks"):
            _answer("run", reason, **({"checks": []} if mode == "checks" and not pending else {}))
            return
        if mode == "checks":
            cmd, env, early = _checks_jail(cfg, server, context, admit=reason,
                                           keep_going=jobs_on, asked=asked, source=source)
            if early:
                _answer("run", early, checks=[])
                return
            _exec(cfg, cmd, env)
        _base, why_run = baseline_says_run(cfg, context["run_id"])
        if why_run:
            _answer("run", why_run)
            return
        cmd, env = prepare_script(cfg, server)
        _exec(cfg, [*cmd, json.dumps(context)], env)
    except Exception as exc:
        sys.stderr.write(f"gate preparation failed: {type(exc).__name__}: {exc}\n")
        raise SystemExit(1) from None
