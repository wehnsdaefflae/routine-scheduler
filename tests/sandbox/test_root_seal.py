"""A granted write root never reopens a sealed path: the seal holds in the kernel wherever a
routine's directory lies inside, at or behind a writable root, and for a child run."""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from helpers import run_context, server_config
from jail_builders import needs_landlock
from rsched.engine.actions import scriptcall, utilcall
from rsched.engine.actions.executor import dispatch
from rsched.engine.children.build import _sub_routine
from rsched.engine.files.seals import write_gate
from rsched.engine.observations.render import format_observation
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.runs.transcript import Transcript
from rsched.sandbox import landlock, rootseal, sandbox, sealtable
from rsched.sandbox.jailnotes import CARVED_NOTE
from rsched.sandbox.microvm import microvm
from rsched.scheduling.gates import prepare

TS = "20261221-060000"
SEALED_FILES = ("routine.yaml", "main.md", "tuning.yaml", "LEDGER.md")
SEALED_DIRS = (".memory", ".ledger", "stages", "runs", ".util_outputs", ".doc_cache")

pytestmark = needs_landlock


@pytest.fixture
def world(tmp_path, make_routine, monkeypatch):
    """Two routines under one routines home, with the temp roots read-only in the toolchain so
    that only a GRANT can make anything below `tmp_path` writable."""
    real = sandbox.toolchain
    scratch = Path(tempfile.gettempdir()).resolve()

    def tmp_read_only():
        ro, rw = real()
        moved = [r for r in rw if scratch.is_relative_to(Path(r).resolve())]
        return [*ro, *moved], [r for r in rw if r not in moved]

    monkeypatch.setattr(sandbox, "toolchain", tmp_read_only)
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


def _ctx(own, server, *roots, **grants):
    ctx = run_context(own, TS, server=server, grants=GrantPolicy(**grants))
    ctx.routine.fs_write_roots = list(roots)
    return ctx


def _child(parent, n: int = 1):
    """The context of a child of `parent`, its workspace holding what a started child's does."""
    ws = parent.run_dir / "sub" / str(n)
    ws.mkdir(parents=True)
    (ws / "main.md").write_text("child recipe\n", encoding="utf-8")
    return replace(parent, routine=_sub_routine(parent.routine, ws, SimpleNamespace(name="m")), run_dir=ws,
                   transcript=Transcript(ws / "transcript.jsonl"), depth=parent.depth + 1,
                   grants=GrantPolicy(is_child=True))


def _spec(ctx) -> dict:
    spec, _cmd = landlock.decode(_wrapped(ctx, "true")[2:])
    return spec


def _wrapped(ctx, command: str) -> list[str]:
    return _wrapped_argv(ctx, ["bash", "-c", command])


def _wrapped_argv(ctx, cmd: list[str]) -> list[str]:
    return sandbox.wrap(cmd, policy=sandbox.policy_for_ctx(ctx),
                        libraries_home=ctx.server.libraries_home, net=True, fs_roots=True,
                        fs_paths=())


def _sh(ctx, command: str) -> subprocess.CompletedProcess:
    return subprocess.run(_wrapped(ctx, command), cwd=ctx.routine.dir, capture_output=True,
                          text=True, timeout=60, check=False)


def _assert_sealed(ctx, routine: Path, names: tuple[str, ...]) -> None:
    """No append, replacement or removal of a sealed entry of `routine` gets through."""
    for name in names:
        at = routine / name
        target = at / "planted.md" if at.is_dir() else at
        before = None if at.is_dir() else at.read_bytes()
        for command in (f"echo pwned >> {target}", f"rm -rf {at}",
                        f"echo pwned > {routine}/state/x && mv {routine}/state/x {target}"):
            assert _sh(ctx, command).returncode != 0, f"{command!r} went through"
        assert at.exists()
        assert (not target.exists()) if before is None else at.read_bytes() == before


@pytest.mark.parametrize("root", ["parent", "two-up", "own"])
def test_a_write_root_over_the_own_dir_opens_nothing_sealed(world, root):
    own, _other, server = world
    ctx = _ctx(own, server,
               {"parent": own.parent, "two-up": own.parent.parent, "own": own}[root])
    _assert_sealed(ctx, own, (*SEALED_FILES, *SEALED_DIRS))


def test_a_child_run_cannot_write_its_routines_sealed_entries(world):
    own, _other, server = world
    child = _child(_ctx(own, server))
    _assert_sealed(child, own, (*SEALED_FILES, *SEALED_DIRS))
    _assert_sealed(_child(child, 2), own, ("routine.yaml", ".memory", "main.md"))


@pytest.mark.parametrize("which", ["home", "the-routine"])
def test_another_routines_config_is_sealed_and_nothing_else_of_it(world, which):
    """The jail says what the file gate says of another routine: its config is refused by name,
    its other entries are the write root's."""
    own, other, server = world
    ctx = _ctx(own, server, other.parent if which == "home" else other)
    _assert_sealed(ctx, other, ("routine.yaml",))
    for name in (".memory/note.md", "main.md", "LEDGER.md", "state/new.json"):
        target = other / name
        assert write_gate(ctx, target.resolve()) is None
        assert _sh(ctx, f"echo ok > {target}").returncode == 0, name
    assert write_gate(ctx, (other / "routine.yaml").resolve()) == sealtable.CONFIG.refusal
    replaced = _sh(ctx, f"echo x > {other}/state/m && mv {other}/state/m {other}/main.md")
    assert replaced.returncode != 0      # the level itself takes no new, moved or removed entry


def test_a_root_that_is_a_link_and_two_roots_over_one_routine_open_nothing(world, tmp_path):
    own, other, server = world
    alias, direct = tmp_path / "alias", tmp_path / "direct"
    alias.symlink_to(own.parent)
    direct.symlink_to(own)
    for roots in ((alias,), (direct,), (own.parent, own), (own.parent.parent, alias, other)):
        ctx = _ctx(own, server, *roots)
        _assert_sealed(ctx, own, ("routine.yaml", ".memory"))
    _assert_sealed(ctx, other, ("routine.yaml",))


def test_a_routine_the_home_reaches_through_a_link_is_sealed_where_it_really_is(world, tmp_path):
    own, other, server = world
    elsewhere = tmp_path / "disk" / "moved"
    elsewhere.parent.mkdir()
    other.rename(elsewhere)
    other.symlink_to(elsewhere)
    _assert_sealed(_ctx(own, server, own.parent, elsewhere.parent), elsewhere, ("routine.yaml",))


def test_a_conversations_dir_is_sealed_like_a_routines(world, tmp_path):
    own, other, server = world
    home = tmp_path / "conversations"
    home.mkdir()
    talk = home / "c1"
    other.rename(talk)
    _assert_sealed(_ctx(talk, server, home), talk, (*SEALED_FILES, *SEALED_DIRS))
    _assert_sealed(_ctx(own, server, home), talk, ("routine.yaml",))


def test_an_archived_routines_config_is_sealed_as_the_file_gate_seals_it(world):
    own, other, server = world
    archived = own.parent / ".archive" / "other-20261201-000000"
    archived.parent.mkdir()
    other.rename(archived)
    ctx = _ctx(own, server, own.parent)
    assert write_gate(ctx, (archived / "routine.yaml").resolve()) == sealtable.CONFIG.refusal
    _assert_sealed(ctx, archived, ("routine.yaml",))
    assert write_gate(ctx, (archived / "main.md").resolve()) is None
    assert _sh(ctx, f"echo ok > {archived}/main.md").returncode == 0


def test_no_command_can_plant_a_routine_directly_under_the_home(world):
    """The name is still free in a directory that holds none; such a directory cannot be made in,
    or moved into, the home, whose own level takes no new entry."""
    own, _other, server = world
    control = own.parent / ".control"
    control.mkdir(exist_ok=True)
    ctx = _ctx(own, server, own.parent)
    assert _sh(ctx, f"mkdir {control}/x && echo a: 1 > {control}/x/routine.yaml").returncode == 0
    for source in (f"{control}/x", f"{own}/state"):
        assert _sh(ctx, f"mv {source} {own.parent}/planted").returncode != 0
    assert not (own.parent / "planted" / "routine.yaml").exists()


def test_a_link_in_the_own_dir_opens_neither_a_sealed_path_nor_the_outside(world, tmp_path):
    """A per-child rule follows a link, which the whole-directory rule never did, so a link met
    while mounting entry by entry gets none: what it points to is open only by another grant."""
    own, other, server = world
    outside = tmp_path / "outside"
    outside.mkdir()
    (own / "alias.yaml").symlink_to("routine.yaml")
    (own / "all").symlink_to(".")
    (other / "out").symlink_to(outside)
    ctx = _ctx(own, server, own.parent)
    assert _sh(ctx, f"echo pwned >> {own}/alias.yaml").returncode != 0
    assert _sh(ctx, f"echo pwned >> {own}/all/routine.yaml").returncode != 0
    assert _sh(ctx, f"echo x > {other}/out/x").returncode != 0
    (own / "peer").symlink_to(other)
    (own / "far").symlink_to(outside)
    for bare in (_ctx(own, server), _ctx(own, server, own.parent)):
        assert _sh(bare, f"echo pwned >> {own}/peer/routine.yaml").returncode != 0
        assert _sh(bare, f"echo x > {own}/far/x").returncode != 0
    assert str(own / "far") not in _spec(_ctx(own, server))["ro"]
    assert _sh(_ctx(own, server, outside), f"echo x > {own}/far/x").returncode == 0


# ---- what keeps working ----------------------------------------------------------------------


@pytest.mark.parametrize("broad", [False, True])
def test_the_own_dirs_unsealed_places_take_new_files_and_its_top_level_does_not(world, broad):
    """The same answers with a broad root as without one."""
    own, _other, server = world
    ctx = _ctx(own, server, *([own.parent] if broad else []))
    for command in ("echo x > state/new.json", "mkdir -p state/deep/er",
                    "echo x > scripts/new.py", "mkdir artifacts/out && echo x > artifacts/out/f",
                    "echo x >> notes.md", "cat routine.yaml main.md LEDGER.md",
                    "mv state/new.json artifacts/moved.json"):
        res = _sh(ctx, command)
        assert res.returncode == 0, f"{command}: {res.stderr}"
    for command in ("echo x > brand-new.md", "mkdir brand-new", "rm notes.md"):
        res = _sh(ctx, command)
        assert res.returncode != 0 and "ermission denied" in res.stderr, command


def test_a_broad_root_still_opens_what_holds_no_routine(world, tmp_path):
    """Siblings that are no routine dir stay whole; the expanded levels take no new entry."""
    own, _other, server = world
    control = own.parent / ".control" / "group-stores" / "s"
    control.mkdir(parents=True)
    ctx = _ctx(own, server, own.parent)
    assert _sh(ctx, f"mkdir {control}/notes && echo x > {control}/notes/a.md").returncode == 0
    assert _sh(ctx, f"cat {own.parent}/other/.memory/../main.md").returncode == 0
    assert _sh(ctx, f"mkdir {own.parent}/newcomer").returncode != 0


def test_recipe_authoring_lifts_the_recipe_under_a_broad_root_too(world):
    own, _other, server = world
    ctx = _ctx(own, server, own.parent, recipe_unlocked=True)
    assert _sh(ctx, "echo x >> main.md && echo x > stages/a.md && echo x >> tuning.yaml"
               ).returncode == 0
    _assert_sealed(ctx, own, ("routine.yaml", ".memory", "LEDGER.md"))


def test_a_child_works_freely_in_its_own_workspace_and_in_no_siblings(world):
    own, _other, server = world
    parent = _ctx(own, server)
    child, sibling = _child(parent, 1), _child(parent, 2)
    res = _sh(child, "mkdir -p artifacts && echo x > artifacts/a.md && echo x > new.csv")
    assert res.returncode == 0, res.stderr
    assert _sh(child, f"echo x > {own}/state/from-child.json").returncode == 0
    assert _sh(child, f"echo x > {sibling.run_dir}/x").returncode != 0
    grandchild = _child(child, 3)
    assert _sh(grandchild, f"echo x > new.csv && echo x > {child.run_dir}/y").returncode == 0


def test_the_nested_engine_files_are_the_file_gates_alone(world):
    """Withholding a file under `state/` would mean mounting `state/` child by child, and no
    command could then create a file there. The gate refuses them; the jail does not."""
    own, _other, server = world
    ctx = _ctx(own, server, own.parent, jobs="on")
    nested = [s for s in sealtable.SEALS if not s.jailed]
    assert {s.name.split("/")[0] for s in nested} == {"state"}
    for seal in nested:
        assert write_gate(ctx, (own / seal.name).resolve()) == seal.refusal
        assert _sh(ctx, f"echo x > {seal.name}").returncode == 0


# ---- git in a routine's own repository -------------------------------------------------------

GIT = "git -c user.name=t -c user.email=t@t -c commit.gpgsign=false"


@pytest.mark.parametrize("broad", [False, True])
def test_git_records_work_and_says_so_when_it_cannot_rewrite_the_config(world, broad):
    """`status`, `add` and `commit` work. A command that must replace `routine.yaml` names it as
    an error and leaves its content; git itself has by then replaced files it could, and a
    switch of revision even exits 0. A broad root changes none of these answers."""
    own, _other, server = world
    ctx = _ctx(own, server, *([own.parent] if broad else []))

    def outside(command: str) -> None:
        subprocess.run(["bash", "-c", command], cwd=own, check=True, capture_output=True)

    outside(f"rm -rf .git && git init -q -b main . && echo one > state/s && {GIT} add -A"
            f" && {GIT} commit -qm one && echo '# two' >> routine.yaml && echo two > state/s"
            f" && {GIT} commit -qam two")
    now = (own / "routine.yaml").read_bytes()

    work = _sh(ctx, f"echo x > state/new && {GIT} status -s && {GIT} add state/new "
                    f"&& {GIT} commit -qm three && {GIT} log --oneline | wc -l")
    assert work.returncode == 0 and work.stdout.split()[-1] == "3", work.stderr

    for command, fails in ((f"{GIT} reset --hard HEAD~2", True),
                           (f"{GIT} checkout HEAD~2 -- routine.yaml", True),
                           (f"{GIT} checkout -q HEAD~2", False)):
        res = _sh(ctx, command)
        assert "routine.yaml" in res.stderr, (command, res)
        assert (res.returncode != 0) is fails, (command, res)
        assert (own / "routine.yaml").read_bytes() == now
        outside(f"{GIT} checkout -qf main && {GIT} reset -q --hard")

    outside("echo '# operator edit' >> routine.yaml")
    edited = (own / "routine.yaml").read_bytes()
    res = _sh(ctx, f"{GIT} stash")
    assert res.returncode != 0 and "routine.yaml" in res.stderr
    assert (own / "routine.yaml").read_bytes() == edited


def test_the_observation_of_a_refused_write_names_the_sealed_file(world):
    """What the RUN reads, a revision switch that exits 0 included."""
    own, _other, server = world
    setup = (f"rm -rf .git && git init -q . && {GIT} add -A && {GIT} commit -qm 1"
             f" && echo '# 2' >> routine.yaml && {GIT} commit -qam 2")
    subprocess.run(["bash", "-c", setup], cwd=own, check=True, capture_output=True)
    ctx = _ctx(own, server, own.parent, actions=frozenset({"shell"}))
    for command in ("echo x > routine.yaml", "git reset --hard HEAD~1", "git checkout -q HEAD~1"):
        obs = dispatch({"kind": "shell", "command": command}, ctx)
        assert "routine.yaml" in str(obs.get("stderr", "")), obs


# ---- bounds and the guest --------------------------------------------------------------------


def test_a_root_with_no_sealed_path_beneath_it_is_one_rule(world, tmp_path):
    own, _other, server = world
    plain = tmp_path / "plain"
    (plain / "sub").mkdir(parents=True)
    spec = _spec(_ctx(own, server, plain))
    assert str(plain) in spec["rw"] and str(plain / "sub") not in spec["rw"]
    assert "carved" not in spec


@pytest.mark.parametrize("entries", [3_000, 10_000])
def test_a_root_over_thousands_of_entries_composes_applies_and_seals(world, entries):
    """However many entries a root holds, its last directory is sealed and open like the first."""
    own, _other, server = world
    per_dir = 100
    dirs = [own.parent / f"many-{i:03d}" for i in range(entries // per_dir)]
    for d in dirs:
        d.mkdir()
        for i in range(per_dir):
            (d / f"some-top-level-entry-{i:03d}.md").touch()
        (d / "routine.yaml").write_text("as it was\n", encoding="utf-8")
    ctx = _ctx(own, server, own.parent)
    assert sum(map(len, _spec(ctx)["under"].values())) > entries
    for d in (dirs[0], dirs[-1]):
        last = d / f"some-top-level-entry-{per_dir - 1:03d}.md"
        assert _sh(ctx, f"echo ok > {last}").returncode == 0
        assert _sh(ctx, f"echo pwned > {d}/routine.yaml").returncode != 0
        assert (d / "routine.yaml").read_text(encoding="utf-8") == "as it was\n"


def test_a_spec_in_several_arguments_reads_back_whole():
    spec = {"rw": [f"/a/{i}" for i in range(40_000)], "net": True}
    pieces = landlock.encode(spec)
    assert len(pieces) > 1 and max(map(len, pieces)) < 128 * 1024
    assert landlock.decode([*pieces, "--", "cmd", "--", "x"]) == (spec, ["cmd", "--", "x"])
    assert landlock.decode(["cmd"]) is None


def test_a_rule_set_past_the_backstop_is_refused_by_name(world, monkeypatch):
    own, _other, server = world
    monkeypatch.setattr(sandbox, "MAX_SPEC_BYTES", 500)
    for i in range(40):
        (own.parent / "other" / f"f{i}").touch()
    with pytest.raises(sandbox.SandboxRefusal, match=str(own.parent)) as refused:
        _wrapped(_ctx(own, server, own.parent), "true")
    assert re.search(rf"{own.parent}/other alone has \d+ entries", str(refused.value))


def test_a_guest_shares_an_expanded_root_whole_and_its_own_landlock_narrows_it(world):
    """The guest runs the same spec, so it needs the root present, not one share per child —
    and a sealed FILE's unsealed neighbours must not cost the call its guest."""
    own, _other, server = world
    ctx = _ctx(own, server, own.parent)
    spec = _spec(ctx)
    assert spec["carved"] == [str(own.parent.resolve())]
    assert not any(Path(p) == own / "routine.yaml" for p in spec["rw"])
    composed = microvm.compose(spec, own)
    assert not isinstance(composed, str), composed
    rows = {path: how for _tag, path, how in composed[0]}
    assert rows[str(own.parent.resolve())] == "rw"
    assert not any(p.startswith(f"{own.parent}/") for p in rows)


def test_a_policy_with_no_run_behind_it_still_seals_its_own_dir(world):
    own, _other, _server = world
    policy = sandbox.SandboxPolicy(own_dir=own, write_roots=(own.parent,))
    mounts = rootseal.mount_write_roots(policy, rootseal.resolved(policy.write_roots))
    assert mounts.carved == [str(own.parent)]
    assert "notes.md" in mounts.under[str(own)] and "routine.yaml" not in mounts.under[str(own)]


# ---- what cannot be judged is sealed, never open ---------------------------------------------


@pytest.fixture
def talks(world):
    """A conversations home holding one conversation, and the context of a run granted it."""
    own, other, server = world
    home = server.conversations_home
    home.mkdir()
    talk = home / "c1"
    other.rename(talk)
    return home, talk, _ctx(own, server, home, actions=frozenset({"shell"}))


@pytest.mark.parametrize("archived", [False, True])
def test_a_level_that_cannot_be_listed_refuses_the_call_by_name(world, talks, archived):
    """A jailed command can take the list right off a directory it owns; the next call must not
    read "no run directories here" from that."""
    own, _other, server = world
    home, talk, ctx = talks
    if archived:
        home = own.parent / ".archive"
        home.mkdir()
        talk = talk.rename(home / "old-1")
        ctx = _ctx(own, server, own.parent)
    before = (talk / "routine.yaml").read_bytes()
    assert _sh(ctx, f"chmod 311 {home}").returncode == 0
    try:
        with pytest.raises(sandbox.SandboxRefusal, match=str(home)):
            _sh(ctx, f"echo pwned >> {talk}/routine.yaml")
        obs = dispatch({"kind": "shell", "command": "true"},
                       replace(ctx, grants=GrantPolicy(actions=frozenset({"shell"}))))
        assert str(home) in obs["stderr"] and "engine" not in obs["stderr"]
        with pytest.raises(prepare.GateError, match=str(home)) as gate:
            prepare._wrap(["true"], sandbox.policy_for_ctx(ctx), server, net=True, fs_roots=True)
        assert "kernel" not in str(gate.value) and ".." not in str(gate.value)
    finally:
        home.chmod(0o755)
    assert (talk / "routine.yaml").read_bytes() == before


@pytest.mark.parametrize("target", ["loop", "/root/x"])
def test_an_entry_that_cannot_be_resolved_hides_none_of_its_neighbours(talks, target):
    home, talk, ctx = talks
    (home / "loop").symlink_to(target)
    _assert_sealed(ctx, talk, ("routine.yaml",))


def test_a_sibling_that_cannot_be_searched_is_sealed_and_breaks_no_call(world):
    own, other, server = world
    ctx = _ctx(own, server, own.parent)
    assert _sh(ctx, f"chmod 600 {other}").returncode == 0
    try:
        assert _sh(ctx, "echo fine > state/x").returncode == 0
        assert _sh(ctx, f"chmod 700 {other}; echo pwned >> {other}/routine.yaml").returncode != 0
    finally:
        other.chmod(0o755)
    assert "pwned" not in (other / "routine.yaml").read_text(encoding="utf-8")


@pytest.mark.parametrize("shape", ["conversations", "archive"])
def test_a_home_empty_at_launch_is_sealed_against_what_arrives_during_the_call(world, shape):
    """A background command outlives its ruleset's facts: the level is expanded while empty."""
    own, other, server = world
    home = server.conversations_home if shape == "conversations" else own.parent / ".archive"
    home.mkdir()
    arrival = home / "c1"
    ctx = _ctx(own, server, home if shape == "conversations" else own.parent)
    os.mkfifo(own / "state" / "go")
    with subprocess.Popen(
        _wrapped(ctx, f"echo up; read go < {own}/state/go; echo pwned >> {arrival}/routine.yaml"),
        cwd=own, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as late:
        assert late.stdout is not None and late.stdout.readline() == "up\n"
        other.rename(arrival)
        (own / "state" / "go").write_text("go\n", encoding="utf-8")
        assert late.wait(timeout=30) != 0
    assert "pwned" not in (arrival / "routine.yaml").read_text(encoding="utf-8")


def test_an_archive_that_is_a_link_is_sealed_where_it_really_is(world, tmp_path):
    own, other, server = world
    disk = tmp_path / "disk" / "arch"
    disk.mkdir(parents=True)
    archived = other.rename(disk / "old-1")
    (own.parent / ".archive").symlink_to(disk)
    _assert_sealed(_ctx(own, server, disk.parent), archived, ("routine.yaml",))


def test_a_config_inside_the_control_directory_does_not_close_it(world):
    """Only the archive holds run directories below the home: everything else hidden there is
    a store that its writers replace files in."""
    own, _other, server = world
    control = own.parent / ".control"
    (control / "snap").mkdir(parents=True)
    (control / "snap" / "routine.yaml").write_text("a: 1\n", encoding="utf-8")
    (control / "routine.yaml").write_text("a: 1\n", encoding="utf-8")
    for root in (own.parent, control):
        assert _sh(_ctx(own, server, root), f"echo q > {control}/r.tmp && mv {control}/r.tmp "
                                            f"{control}/restart.request").returncode == 0


# ---- between composing and applying ------------------------------------------------------------


def test_a_run_directory_that_arrives_while_composing_is_not_opened(world, monkeypatch):
    own, other, server = world
    late = own.parent / "late"
    real = rootseal._sealed_tree

    def then_it_arrives(policy, roots):
        tree = real(policy, roots)
        other.rename(late)
        return tree

    monkeypatch.setattr(rootseal, "_sealed_tree", then_it_arrives)
    res = _sh(_ctx(own, server, own.parent), f"echo pwned >> {late}/routine.yaml")
    assert res.returncode != 0
    assert "pwned" not in (late / "routine.yaml").read_text(encoding="utf-8")


def _swap(ctx, at: Path, target: Path) -> None:
    assert _sh(ctx, f"mv {at} {at}.bak && ln -s {target} {at}").returncode == 0


@pytest.mark.parametrize("depth", ["root", "above-the-root"])
def test_a_root_replaced_by_a_link_after_composing_refuses_the_call(world, depth):
    own, other, server = world
    store = own.parent / ".control" / "stores" / "s"
    store.mkdir(parents=True)
    (other / "s").mkdir()
    cmd = _wrapped(_ctx(own, server, store), f"echo pwned >> {other}/routine.yaml; "
                                             f"echo pwned > {other}/s/x")
    at, target = (store, other) if depth == "root" else (store.parent, other)
    _swap(_ctx(own, server, own.parent), at, target)
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    assert res.returncode == landlock.EXIT_SANDBOX_FAILED and str(store) in res.stderr
    assert "pwned" not in (other / "routine.yaml").read_text(encoding="utf-8")
    assert not (other / "s" / "x").exists()


def test_a_read_root_replaced_by_a_link_opens_nothing_and_a_linked_one_is_read(world, tmp_path):
    own, _other, server = world
    (store := own.parent / ".control" / "s").mkdir(parents=True)
    (store / "k").write_text("mine", encoding="utf-8")
    (alias := own.parent / ".control" / "alias").symlink_to(store)
    ctx = _ctx(own, server)
    ctx.routine.fs_read_roots = [alias]
    assert _sh(ctx, f"cat {alias}/k").stdout == "mine"
    ctx.routine.fs_read_roots = [store]
    cmd = _wrapped(ctx, f"cat {store}/k")
    store.rename(store.with_name("s.bak"))
    store.symlink_to(store.with_name("s.bak"))
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    assert res.returncode == landlock.EXIT_SANDBOX_FAILED and not res.stdout
    assert res.stderr == (f"sandbox: {store} was replaced by a symbolic link while the jail was "
                          f"being built. The command was not run.\n")


def test_a_jail_refusal_reaches_the_run_as_one_and_not_as_the_commands_failure(world, monkeypatch):
    own, other, server = world
    (store := own.parent / ".control" / "s").mkdir(parents=True)
    ctx = _ctx(own, server, store, actions=frozenset({"shell"}))
    compose = sandbox.wrap

    def then_swapped(cmd, **kw):
        out = compose(cmd, **kw)
        store.rename(store.with_name("s.bak"))
        store.symlink_to(other)
        return out

    monkeypatch.setattr(sandbox, "wrap", then_swapped)
    said = format_observation(dispatch({"kind": "shell", "command": "exit 3"}, ctx))
    assert said.startswith("OBSERVATION (shell NOT run — the jail refused it): " + str(store))
    assert "exit 97" not in said and "Errno" not in said


@pytest.mark.parametrize(("code", "refused"), [
    (landlock.EXIT_SANDBOX_FAILED, True), (landlock.EXIT_NOT_COMPOSED, True), (3, False)])
def test_a_util_the_jail_refused_is_not_counted_against_the_util(world, monkeypatch, code, refused):
    own, _other, server = world
    ctx = _ctx(own, server)
    counted = []
    monkeypatch.setattr(utilcall.library, "exists", lambda *_a: True)
    monkeypatch.setattr(utilcall, "run_and_book",
                        lambda *_a, **_k: (code, "", f"{landlock.REFUSED}/x was replaced."))
    monkeypatch.setattr(type(ctx), "count_util", lambda _self, *a: counted.append(a))
    obs = utilcall.do_util({"kind": "util", "name": "probe", "args": []}, ctx)
    said = format_observation(obs)
    assert ("NOT run — the jail refused it): /x was replaced." in said) is refused
    assert ("hint" in obs) is not refused and bool(counted) is not refused


def test_a_script_the_jail_refused_earns_no_usage_line_and_no_free_retry(world, monkeypatch):
    own, _other, server = world
    (own / "scripts" / "poll.py").write_text(
        '"""poll — look.\n\nusage: poll [--json]\n"""\n', encoding="utf-8")
    ctx = _ctx(own, server)
    action = {"kind": "script", "name": "poll", "args": []}
    err = "sandbox: /x was replaced."
    monkeypatch.setattr(scriptcall.scripts, "run_script", lambda *_a, **_k: (2, "", err))
    obs = scriptcall.do_script(action, ctx)
    assert "usage" not in obs and "NOT run — the jail refused it" in format_observation(obs)
    err = "usage: poll [--json]"
    assert "usage" in scriptcall.do_script(action, ctx)


def test_a_root_flipped_by_a_running_command_never_opens_its_target(world):
    own, other, server = world
    store = own.parent / ".control" / "s"
    store.mkdir(parents=True)
    ctx = _ctx(own, server, own.parent, store)
    flip = ("import ctypes, os\nlibc = ctypes.CDLL(None)\n"
            f"os.symlink({str(other)!r}, {str(store) + '2'!r})\nprint('up', flush=True)\n"
            f"while True: libc.renameat2(-100, {os.fsencode(store)!r}, -100, "
            f"{os.fsencode(store) + b'2'!r}, 2)")
    with subprocess.Popen(_wrapped_argv(ctx, [sys.executable, "-c", flip]),
                          stdout=subprocess.PIPE, text=True) as racer:
        try:
            assert racer.stdout is not None and racer.stdout.readline() == "up\n"
            until = time.monotonic() + 6
            while time.monotonic() < until:
                with contextlib.suppress(sandbox.SandboxRefusal):   # refused is safe too
                    _sh(ctx, f"echo pwned >> {other}/routine.yaml")
                assert "pwned" not in (other / "routine.yaml").read_text(encoding="utf-8")
        finally:
            racer.kill()


# ---- what a routine without such a root pays, and what a run is told ---------------------------


def test_a_plain_root_looks_at_no_home_and_composes_whole_tree_rules(world, tmp_path, monkeypatch):
    own, _other, server = world
    plain = tmp_path / "plain"
    plain.mkdir()
    looked = []
    real = os.scandir
    monkeypatch.setattr(os, "scandir", lambda at=".": looked.append(str(at)) or real(at))
    for roots in ((), (plain,), (own.parent / ".control",)):
        spec = _spec(_ctx(own, server, *roots))
        children = {str(own / n) for n in ("state", "scripts", "artifacts", "notes.md")}
        toolchain = set(rootseal.resolved(sandbox.toolchain()[1]))
        assert set(spec) == {"ro", "rw", "ls", "net", "real"}
        assert children <= set(spec["rw"])
        assert {r for r in spec["rw"] if not r.startswith(f"{own}/")} \
            == toolchain | {str(r) for r in roots}
        assert set(roots) <= set(map(Path, spec["ro"]))      # a write root reads too
    assert not {str(own.parent), str(server.conversations_home)} & set(looked)


def test_a_refused_write_under_an_expanded_root_says_why_and_what_to_do(world, tmp_path):
    own, other, server = world
    plain = tmp_path / "plain"
    plain.mkdir()
    ctx = _ctx(own, server, own.parent, plain, actions=frozenset({"shell"}))
    note = f"[note] {own.parent}: {CARVED_NOTE}"
    for command in (f"mkdir {own.parent}/new", f"sed -i s/a/b/ {other}/main.md"):
        obs = dispatch({"kind": "shell", "command": command}, ctx)
        assert obs["exit"] != 0 and note in format_observation(obs), obs
    for command in ("false", "echo fine"):
        assert "[note]" not in format_observation(
            dispatch({"kind": "shell", "command": command}, ctx))
    ctx = _ctx(own, server, plain, actions=frozenset({"shell"}))
    assert "[note]" not in format_observation(
        dispatch({"kind": "shell", "command": f"mkdir {own.parent}/new"}, ctx))


def test_the_prompt_guide_quotes_the_note_as_the_run_reads_it():
    guide = Path(__file__).parents[2] / "docs" / "prompt-anatomy.md"
    assert f"`[note] <root>: {CARVED_NOTE}`" in guide.read_text(encoding="utf-8")
