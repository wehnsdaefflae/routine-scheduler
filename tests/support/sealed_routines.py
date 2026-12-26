"""Two routines under one home and the real jail around a command one of them runs: the contexts, the
composed argv, and the check that nothing sealed gave way."""

from __future__ import annotations

import shlex
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from helpers import run_context, server_config
from jail_builders import close_tmp
from rsched.engine.children.build import _sub_routine
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.runs.transcript import Transcript
from rsched.sandbox import landlock, sandbox

TS = "20261221-060000"
SEALED_FILES = ("routine.yaml", "main.md", "tuning.yaml", "LEDGER.md")
SEALED_DIRS = (".memory", ".ledger", "stages", "runs", ".util_outputs", ".doc_cache")


def sealed_world(tmp_path, make_routine, monkeypatch):
    """`(own, other, server)`: two routines holding every sealed entry, a strict jail, and the
    temp roots closed so that only a grant makes anything below `tmp_path` writable."""
    close_tmp(monkeypatch)
    own, other = make_routine(slug="own"), make_routine(slug="other")
    assert own.parent == other.parent
    for d in (own, other):
        for name in (*SEALED_DIRS, "state", "scripts", "artifacts"):
            (d / name).mkdir(exist_ok=True)
        for name in SEALED_FILES[1:]:
            (d / name).write_text("as it was\n", encoding="utf-8")
        (d / "notes.md").write_text("n\n", encoding="utf-8")
    server = server_config(libraries_home=tmp_path / "libraries", routines_home=own.parent,
                           conversations_home=tmp_path / "conversations", sandbox="strict")
    (server.libraries_home / "utils").mkdir(parents=True, exist_ok=True)
    return own, other, server


def granted(own, server, *roots, **grants):
    """The context of a run of `own` whose write roots are `roots`."""
    ctx = run_context(own, TS, server=server, grants=GrantPolicy(**grants))
    ctx.routine.fs_write_roots = list(roots)
    return ctx


def child_of(parent, n: int = 1):
    """The context of a child of `parent`, its workspace holding what a started child's does."""
    ws = parent.run_dir / "sub" / str(n)
    ws.mkdir(parents=True)
    (ws / "main.md").write_text("child recipe\n", encoding="utf-8")
    return replace(parent, routine=_sub_routine(parent.routine, ws, SimpleNamespace(name="m")),
                   run_dir=ws, transcript=Transcript(ws / "transcript.jsonl"),
                   depth=parent.depth + 1, grants=GrantPolicy(is_child=True))


def wrapped_argv(ctx, cmd: list[str]) -> list[str]:
    return sandbox.wrap(cmd, policy=sandbox.policy_for_ctx(ctx),
                        libraries_home=ctx.server.libraries_home, net=True, fs_roots=True,
                        fs_paths=())


def wrapped(ctx, command: str) -> list[str]:
    return wrapped_argv(ctx, ["bash", "-c", command])


def spec_of(ctx) -> dict:
    spec, _cmd = landlock.decode(wrapped(ctx, "true")[2:])
    return spec


def jail_sh(ctx, command: str) -> subprocess.CompletedProcess:
    """`command` run by bash in the routine's directory, behind the real jail."""
    return subprocess.run(wrapped(ctx, command), cwd=ctx.routine.dir, capture_output=True,
                          text=True, timeout=60, check=False)


def assert_sealed(ctx, routine: Path, names: tuple[str, ...]) -> None:
    """No append, replacement or removal of a sealed entry of `routine` gets through. One jailed
    shell tries them all and names each that did."""
    before, tries = {}, []
    for name in names:
        at = routine / name
        target = at / "planted.md" if at.is_dir() else at
        before[at] = (target, None if at.is_dir() else at.read_bytes())
        tries += [f"echo pwned >> {target}", f"rm -rf {at}",
                  f"echo pwned > {routine}/state/x && mv {routine}/state/x {target}"]
    res = jail_sh(ctx, "\n".join(f"( {t} ) && echo {shlex.quote(f'went through: {t}')}"
                                 for t in tries) + "\necho tried them all")
    assert res.stdout == "tried them all\n", res.stdout + res.stderr
    for at, (target, content) in before.items():
        assert at.exists()
        assert (not target.exists()) if content is None else at.read_bytes() == content
