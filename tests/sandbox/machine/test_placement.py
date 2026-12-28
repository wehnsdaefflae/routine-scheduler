"""Where each kind of command runs. A routine in the virtual machine has every one of them there,
and one that cannot go there does not run at all: each test takes the broker away, does the same
again and finds nothing done. The machine here is `machine_builders`' own broker, whose guest runs a
command locally, so what a command leaves behind shows that it ran."""

from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from machine.broker.stage import Judge
from machine.broker.tree import parse

from docread_builders import text_pdf
from helpers import OUTCOME_SCRIPT, needs_uv
from machine_runs import machine_runs, util_text
from rsched.config.outcome import OutcomeConfig
from rsched.engine.actions import authoring
from rsched.engine.children.build import _sub_routine
from rsched.engine.files import docread
from rsched.engine.finish import exitchecks, outcome
from rsched.engine.loop import machinelease
from rsched.engine.observations.commands import _jail_note
from rsched.execution import exchange, scriptenv, scripts, shellrun, utils_run
from rsched.sandbox import jailnotes, landlock, sandbox
from rsched.sandbox.machine import client as machineclient
from rsched.sandbox.machine import place
from rsched.sandbox.refusal import SandboxRefusal
from rsched.scheduling.gates import prepare

TIMES = '''"""{name} — a test script.

usage: {name}
{extra}"""
import pathlib
mark = pathlib.Path("ran-{name}")
mark.write_text(str(int(mark.read_text()) + 1) if mark.exists() else "1")
'''


@pytest.fixture
def vm(monkeypatch):
    with machine_runs(monkeypatch) as found:
        yield found


def script(ctx, name: str, extra: str = "", body: str = "") -> None:
    folder = ctx.routine.dir / "scripts"
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.py").write_text(TIMES.format(name=name, extra=extra) + body)


def times(ctx, name: str) -> int:
    mark = ctx.routine.dir / f"ran-{name}"
    return int(mark.read_text()) if mark.exists() else 0


def run_script(ctx, name: str):
    return scripts.run_script(ctx.routine.dir, name, [], policy=sandbox.policy_for_ctx(ctx),
                              libraries_home=ctx.server.libraries_home)


def run_util(ctx, name: str, **options):
    return utils_run.run_util(ctx.server.libraries_home, name, [], cwd=ctx.routine.dir,
                              policy=sandbox.policy_for_ctx(ctx), **options)


@needs_uv
def test_a_util_and_its_dependency_install(vm):
    ctx = vm.ctx()
    vm.util("greet", body="open('greeted', 'a').write('x')")
    assert run_util(ctx, "greet")[0] == 0
    install, call = vm.ran()                       # without the network, so installed beforehand
    assert install["argv"][:3] == ["uv", "sync", "--script"]
    assert call["argv"][:3] == ["uv", "run", "--script"]
    vm.gone()
    code, _, err = run_util(ctx, "greet")
    assert code == 97 and "The command was not run" in err
    assert (ctx.routine.dir / "greeted").read_text() == "x"


def test_a_script(vm):
    ctx = vm.ctx()
    script(ctx, "count")
    assert run_script(ctx, "count")[0] == 0
    assert vm.ran()[-1]["argv"][-1].endswith("scripts/count.py")
    vm.gone()
    code, _, err = run_script(ctx, "count")
    assert code == 97 and err.startswith("sandbox: ")
    assert times(ctx, "count") == 1


def test_a_shell_command(vm):
    ctx = vm.ctx()

    def shell():
        return shellrun.run_shell("echo x >> shelled; echo out; echo err >&2; exit 3",
                                  policy=sandbox.policy_for_ctx(ctx), timeout=60,
                                  libraries_home=ctx.server.libraries_home, cwd=ctx.routine.dir)

    done = shell()
    assert (done["exit"], done["stdout"], done["stderr"]) == (3, "out\n", "err\n")
    assert vm.ran()[-1]["argv"][:2] == ["bash", "-c"]
    vm.gone()
    assert shell()["exit"] == 97
    assert (ctx.routine.dir / "shelled").read_text() == "x\n"


def test_a_scripts_venv_build(vm):
    ctx = vm.ctx()

    def build():
        return scriptenv._build([["sh", "-c", "echo x >> built"]], ctx.routine.dir,
                                policy=sandbox.policy_for_ctx(ctx), screen=False, fs_paths=(),
                                libraries_home=ctx.server.libraries_home, aborted=None)

    assert build() is None
    assert vm.ran()[-1]["argv"][-1] == "echo x >> built"
    vm.gone()
    assert "The command was not run" in str(build())
    assert (ctx.routine.dir / "built").read_text() == "x\n"


@needs_uv
def test_the_selftest_of_a_util_a_run_writes(vm):
    ctx = vm.ctx()
    content = util_text("fresh", "(none)", "print('selftest ok')")

    def write():
        return authoring.utils_stage.write_selftested(
            ctx.server.libraries_home, "fresh", content, message="fresh",
            policy=sandbox.base_policy(ctx.server, sandbox.place_for_ctx(ctx)),
            routines_home=ctx.server.routines_home)

    ok, said = write()
    assert ok, said
    assert vm.ran()[-1]["argv"][-1] == "--selftest"
    vm.gone()
    (ctx.server.libraries_home / "utils" / "fresh" / "main.py").unlink()
    ok, said = write()
    assert not ok and "The command was not run" in said
    assert not (ctx.server.libraries_home / "utils" / "fresh" / "main.py").exists()


@needs_uv
def test_the_conversion_of_a_document(vm):
    """The util writes into the exchange folder, which the machine shows; the cache is sealed."""
    ctx = vm.ctx()
    vm.util("doc-read", body=(
        "import json, sys\nout = sys.argv[sys.argv.index('--out') + 1]\n"
        "open(out, 'w').write('page one')\n"
        "print(json.dumps({'format': 'pdf', 'pages_total': 1, 'pages': [1, 1]}))"))
    source = text_pdf(ctx.routine.dir / "one.pdf", ["Hello"])
    done = docread.converted(ctx, source, "pdf")
    assert not isinstance(done, str), done
    assert done.text.read_text() == "page one"
    assert f"/{exchange.EXCHANGE_DIR}/document-" in " ".join(vm.ran()[-1]["argv"])
    assert not list((ctx.routine.dir / exchange.EXCHANGE_DIR).iterdir())
    vm.gone()
    other = text_pdf(ctx.routine.dir / "two.pdf", ["Other"])
    assert "The command was not run" in str(docread.converted(ctx, other, "pdf"))


def test_an_exit_check(vm):
    ctx = vm.ctx()
    script(ctx, "check")
    assert exitchecks._script({"name": "check"}, ctx) == (True, "")
    assert vm.ran()[-1]["argv"][-1].endswith("scripts/check.py")
    vm.gone()
    held, why = exitchecks._script({"name": "check"}, ctx)
    assert not held and "exited 97" in why
    assert times(ctx, "check") == 1


def test_the_outcome_script(vm):
    contract = OutcomeConfig.model_validate(
        {"principal": "the operator", "measures": [{"id": "replies", "label": "replies"}]})
    ctx = vm.ctx(outcome=contract)
    (ctx.routine.dir / "scripts").mkdir()
    (ctx.routine.dir / "scripts" / "outcome.py").write_text(OUTCOME_SCRIPT)
    assert outcome.measure(ctx) == {"values": {"replies": 3}}
    assert vm.ran()[-1]["argv"][-1].endswith("scripts/outcome.py")
    vm.gone()
    assert "The command was not run" in (outcome.measure(ctx) or {})["error"]


def test_the_admission_script_goes_there_and_the_engines_own_checks_do_not(vm):
    """The declarative checks are the engine's code: an idle fire must not wake the machine."""
    ctx = vm.ctx()
    script(ctx, "admit")
    cmd, _ = prepare.prepare_script(ctx.routine, ctx.server)
    assert "/sandbox/machine/client.py" in " ".join(cmd)
    if landlock.abi_version() < landlock.NET_ABI:
        # A bare `return` here PASSED on such a host, so the suite's most important "nothing
        # falls into the machine" assertion could disable itself without saying a word.
        pytest.skip(f"the gate's own jail needs Landlock ABI {landlock.NET_ABI}; this host has "
                    f"{landlock.abi_version()}, so it answers no check at all")
    checks, _, _ = prepare.prepare_checks(ctx.routine, ctx.server, {}, "r1")
    assert "/sandbox/machine/client.py" not in " ".join(checks)


@needs_uv
def test_a_routine_without_the_permission_opens_no_screen_however_it_calls(vm):
    """What sends a command to the screen is its declared `calls:` tree, which a RUN writes
    itself — so the permission is asked beside it: a landlocked routine that was never given a
    screen cannot reach the machine by declaring `calls: desktop`, and is told it has none.
    """
    ctx = vm.ctx(isolation="landlock", permissions=[])
    vm.util("desktop")
    vm.util("steers", calls="desktop", body="open('steered', 'a').write('x')")
    script(ctx, "drives", extra="calls: steers\n")
    with machinelease.held(ctx, lambda: False):
        for run in (lambda: run_util(ctx, "steers"), lambda: run_script(ctx, "drives")):
            code, _, err = run()
            assert (code, err) == (0, ""), "it runs — on the host, where there is no screen"
        assert vm.ran() == [], "and the machine was never asked for anything"


@needs_uv
def test_the_screen_is_in_the_machine_for_a_routine_that_is_not(vm):
    """`desktop`, and a util or script whose `calls:` reach it, go whole; everything else the
    routine runs stays on the host, and so does nothing of the former when the broker is gone."""
    ctx = vm.ctx(isolation="landlock", permissions=["desktop-sessions"])
    vm.util("desktop")
    vm.util("steers", calls="desktop", body="open('steered', 'a').write('x')")
    vm.util("plain")
    script(ctx, "drives", extra="calls: steers\n")
    script(ctx, "count")
    assert run_util(ctx, "plain")[0] == 0 and run_script(ctx, "count")[0] == 0
    assert vm.ran() == []
    with machinelease.held(ctx, lambda: False):
        for run in (lambda: run_util(ctx, "desktop"), lambda: run_util(ctx, "steers"),
                    lambda: run_script(ctx, "drives")):
            before = len(vm.ran())
            code, _, err = run()
            assert (code, err) == (0, "")
            assert len(vm.ran()) > before
    vm.gone()
    for code, _, err in (run_util(ctx, "steers"), run_script(ctx, "drives")):
        assert landlock.refusal(code, err), (code, err)
    assert (ctx.routine.dir / "steered").read_text() == "x"


def _request(policy, ctx) -> list[str]:
    cmd = sandbox.wrap(["true"], policy=policy, libraries_home=ctx.server.libraries_home, net=True,
                       fs_roots=True, fs_paths=(), screen=True)
    assert cmd[:2] == [sys.executable, "-I"]
    return cmd[3:cmd.index("--")]


def test_a_screen_without_a_routine_is_refused(vm):
    with pytest.raises(SandboxRefusal, match="not started for a routine"):
        sandbox.wrap(["true"], policy=sandbox.base_policy(vm.server), net=True, fs_roots=False,
                     libraries_home=vm.server.libraries_home, fs_paths=(), screen=True)


def test_the_machine_is_shown_the_routines_entries_and_no_seal(vm):
    ctx = vm.ctx()
    home = ctx.routine.dir
    (home / "routine.yaml").write_text("slug: alpha\n")
    for name in ("state", ".memory", "inbox"):
        (home / name).mkdir()
    rows = {Path(row["path"]).name: row["mode"]
            for row in sandbox.run_tree(sandbox.policy_for_ctx(ctx), ctx.server.libraries_home)}
    assert rows["alpha"] == "list" and rows["routine.yaml"] == "ro"
    # `state` holds nothing the host writes under a lock here, so it stays plainly writable;
    # `inbox` is one of those files whatever it holds — see the cross-written test below.
    assert rows["state"] == "rw" and rows["inbox"] == "ro"
    assert ".memory" not in rows and "runs" not in rows


def test_what_the_host_writes_under_a_lock_is_never_writable_in_the_machine(vm):
    """A lock does not cross the share (unit 0: the host held SQLite's write lock, the guest
    wrote anyway, the host's commit failed and the guest's row was lost), so every file the
    engine writes under one while a run's commands work is settled on the host side and seen
    read-only here: `.git` (the autocommit's lock), `inbox` (`inbox/.lock`) and
    `state/jobs.json` (the `job` action's). Each stays readable.
    """
    ctx = vm.ctx()
    home = ctx.routine.dir
    (home / "routine.yaml").write_text("slug: alpha\n")
    for name in (".git", "inbox", "state"):
        (home / name).mkdir()
    (home / "state" / "jobs.json").write_text("{}")
    (home / "state" / "mine.json").write_text("{}")
    rows = {row["path"]: row["mode"]
            for row in sandbox.run_tree(sandbox.policy_for_ctx(ctx), ctx.server.libraries_home)}
    assert rows[str(home / ".git")] == "ro"
    assert rows[str(home / "inbox")] == "ro"
    assert rows[str(home / "state")] == "list"
    assert rows[str(home / "state" / "jobs.json")] == "ro"
    assert rows[str(home / "state" / "mine.json")] == "rw", "the routine's own state still is"


def _child(ctx):
    """A child run of `ctx` as `build_child` wires one, with its workspace."""
    sub = ctx.run_dir / "sub" / "1"
    (sub / "state").mkdir(parents=True)
    (sub / "main.md").write_text("x")
    return dataclasses.replace(ctx, run_dir=sub, depth=1, routine=_sub_routine(
        ctx.routine, sub, SimpleNamespace(name="m")))


def test_a_child_run_may_make_files_in_its_workspace_there_too(vm):
    """The jail opens a child's workspace whole, and the routine around it only entry by entry."""
    ctx = vm.ctx()
    home = ctx.routine.dir
    (home / "routine.yaml").write_text("slug: alpha\n")
    (home / "state").mkdir()
    child = _child(ctx)
    rows = {row["path"]: row["mode"]
            for row in sandbox.run_tree(sandbox.policy_for_ctx(child), ctx.server.libraries_home)}
    sub = str(child.routine.dir)
    assert rows[sub] == "rw" and not [path for path in rows if path.startswith(f"{sub}/")]
    assert rows[str(home)] == "list" and rows[str(home / "state")] == "rw"
    assert rows[str(home / "routine.yaml")] == "ro"


def test_the_root_helper_takes_every_tree_a_run_asks_for(vm):
    """The helper judges each entry itself; one it refuses costs the run its lease."""
    env, store = vm.world.env, vm.home / "routines" / ".control" / "group-stores" / "pool"
    store.mkdir(parents=True)
    other = vm.home / "routines" / "beta"
    (other / "routine.yaml").write_text("slug: beta\n")
    (other / "state").mkdir()
    judge = Judge(env.share_roots, env.run_homes, (), (env.control, env.state))
    ctx = vm.ctx(fs_write_roots=[store, other], fs_read_roots=[vm.home / "routines"])
    (ctx.routine.dir / "routine.yaml").write_text("slug: alpha\n")
    for run in (ctx, _child(ctx)):
        rows = parse(sandbox.run_tree(sandbox.policy_for_ctx(run), ctx.server.libraries_home))
        assert {store.name, "beta", "alpha"} <= {Path(row.path).name for row in rows}
        for row in rows:
            judge.check(row)


def test_no_login_enters_the_machine_unasked(vm, monkeypatch):
    ctx = vm.ctx()
    policy = sandbox.policy_for_ctx(ctx)
    spec = json.loads("".join(_request(policy, ctx)))["spec"]
    named = " ".join([*spec["ro"], *spec["rw"]])
    assert "/.claude" not in named and "/.config/gh" not in named


def test_a_root_behind_a_link_is_refused_by_its_real_name(vm):
    ctx = vm.ctx()
    real = vm.home / "real"
    real.mkdir()
    (vm.home / "link").symlink_to(real)
    ctx = vm.ctx(fs_write_roots=[vm.home / "link"])
    with pytest.raises(SandboxRefusal, match=str(real)):
        _request(sandbox.policy_for_ctx(ctx), ctx)


def test_a_command_that_missed_a_login_there_is_told_where_it_ran(vm):
    ctx, said = vm.ctx(), "error: not logged in"
    notes = jailnotes.jail_notes(sandbox.policy_for_ctx(ctx), "", said, 1)
    assert "virtual machine" in _jail_note(notes)
    jailed = vm.ctx(isolation="landlock")
    assert "machine_logins" not in jailnotes.jail_notes(sandbox.policy_for_ctx(jailed), "", said, 1)


def test_a_directory_under_no_home_borrows_nobodys_user(vm):
    """A user is named from (home, slug), and the home was matched by path with `routines` as
    the fallback — so a run from outside the homes (`run-once <dir>`, a relocated routine, a
    test tree) took the Linux user, home disk and screen of a REAL routine of that name. It
    now has no place, and whoever needs one is refused by name.
    """
    outside = vm.home / "elsewhere" / "alpha"
    (outside / "state").mkdir(parents=True)
    (outside / "routine.yaml").write_text("slug: alpha\n")
    cfg = SimpleNamespace(dir=outside, owner=None, isolation="vm", permissions=[])
    settled = place.place_of(vm.server, cfg)
    assert settled.homeless == str(outside)
    with pytest.raises(SandboxRefusal, match="none of the instance's homes"):
        _ = settled.user


def test_a_command_whose_machine_was_lost_is_told_not_to_simply_run_it_again(vm):
    """The client answers that exit when the machine went while the command was there, and
    above it the code was an ordinary failure — so a run read a non-zero exit and was offered
    the usual repair-and-retry hint, which is the opposite of what the design requires.
    """
    notes = jailnotes.jail_notes(sandbox.policy_for_ctx(vm.ctx()), "", "[machine] gone",
                                 machineclient.EXIT_EFFECTS_UNKNOWN)
    assert "machine_effects_unknown" in notes
    said = _jail_note(notes)
    assert "unknown" in said and "not simply run it again" in said
