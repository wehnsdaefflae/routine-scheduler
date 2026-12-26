"""A granted write root never reopens a sealed path: the seal holds in the kernel wherever a routine's
directory lies inside, at or behind a writable root, for a child run, and where the level above it
cannot be judged."""

from __future__ import annotations

import os
import subprocess
from dataclasses import replace

import pytest

from jail_builders import needs_landlock
from rsched.engine.actions.executor import dispatch
from rsched.engine.files.seals import write_gate
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.sandbox import rootseal, sandbox, sealtable
from rsched.scheduling.gates import prepare
from sealed_routines import (
    SEALED_DIRS,
    SEALED_FILES,
    assert_sealed,
    child_of,
    granted,
    jail_sh,
    sealed_world,
    spec_of,
    wrapped,
)

pytestmark = needs_landlock


@pytest.fixture
def world(tmp_path, make_routine, monkeypatch):
    return sealed_world(tmp_path, make_routine, monkeypatch)


@pytest.mark.slow     # waits for a jailed shell
@pytest.mark.parametrize("root", ["parent", "two-up", "own"])
def test_a_write_root_over_the_own_dir_opens_nothing_sealed(world, root):
    own, _other, server = world
    ctx = granted(own, server,
                  {"parent": own.parent, "two-up": own.parent.parent, "own": own}[root])
    assert_sealed(ctx, own, (*SEALED_FILES, *SEALED_DIRS))


@pytest.mark.slow     # waits for two jailed shells
def test_a_child_run_cannot_write_its_routines_sealed_entries(world):
    own, _other, server = world
    child = child_of(granted(own, server))
    assert_sealed(child, own, (*SEALED_FILES, *SEALED_DIRS))
    assert_sealed(child_of(child, 2), own, ("routine.yaml", ".memory", "main.md"))


@pytest.mark.parametrize("root", ["runs", "sub"])
def test_a_childs_write_root_inside_the_run_history_opens_its_own_workspace_alone(world, root):
    """A root below the sealed `runs/` and above the child's workspace is narrowed to the
    workspace: neither a sibling's nor the parent's transcript is the child's to write."""
    own, _other, server = world
    parent = granted(own, server)
    child, sibling = child_of(parent, 1), child_of(parent, 2)
    child.routine.fs_write_roots = [{"runs": own / "runs", "sub": parent.run_dir / "sub"}[root]]
    assert jail_sh(child, f"echo x > {child.run_dir}/new.csv").returncode == 0
    for closed in (sibling.run_dir / "x", parent.run_dir / "x", own / "runs" / "x"):
        assert jail_sh(child, f"echo x > {closed}").returncode != 0, closed
        assert not closed.exists()


@pytest.mark.slow     # waits for a jailed shell per entry
@pytest.mark.parametrize("which", ["home", "the-routine"])
def test_another_routines_config_is_sealed_and_nothing_else_of_it(world, which):
    """The jail says what the file gate says of another routine: its config is refused by name,
    its other entries are the write root's."""
    own, other, server = world
    ctx = granted(own, server, other.parent if which == "home" else other)
    assert_sealed(ctx, other, ("routine.yaml",))
    for name in (".memory/note.md", "main.md", "LEDGER.md", "state/new.json"):
        target = other / name
        assert write_gate(ctx, target.resolve()) is None
        assert jail_sh(ctx, f"echo ok > {target}").returncode == 0, name
    assert write_gate(ctx, (other / "routine.yaml").resolve()) == sealtable.CONFIG.refusal
    replaced = jail_sh(ctx, f"echo x > {other}/state/m && mv {other}/state/m {other}/main.md")
    assert replaced.returncode != 0      # the level itself takes no new, moved or removed entry


@pytest.mark.slow     # waits for five jailed shells
def test_a_root_that_is_a_link_and_two_roots_over_one_routine_open_nothing(world, tmp_path):
    own, other, server = world
    alias, direct = tmp_path / "alias", tmp_path / "direct"
    alias.symlink_to(own.parent)
    direct.symlink_to(own)
    for roots in ((alias,), (direct,), (own.parent, own), (own.parent.parent, alias, other)):
        ctx = granted(own, server, *roots)
        assert_sealed(ctx, own, ("routine.yaml", ".memory"))
    assert_sealed(ctx, other, ("routine.yaml",))


def test_a_routine_the_home_reaches_through_a_link_is_sealed_where_it_really_is(world, tmp_path):
    own, other, server = world
    elsewhere = tmp_path / "disk" / "moved"
    elsewhere.parent.mkdir()
    other.rename(elsewhere)
    other.symlink_to(elsewhere)
    assert_sealed(granted(own, server, own.parent, elsewhere.parent), elsewhere, ("routine.yaml",))


def test_a_conversations_dir_is_sealed_like_a_routines(world, tmp_path):
    own, other, server = world
    home = tmp_path / "conversations"
    home.mkdir()
    talk = home / "c1"
    other.rename(talk)
    assert_sealed(granted(talk, server, home), talk, (*SEALED_FILES, *SEALED_DIRS))
    assert_sealed(granted(own, server, home), talk, ("routine.yaml",))


def test_an_archived_routines_config_is_sealed_as_the_file_gate_seals_it(world):
    own, other, server = world
    archived = own.parent / ".archive" / "other-20261201-000000"
    archived.parent.mkdir()
    other.rename(archived)
    ctx = granted(own, server, own.parent)
    assert write_gate(ctx, (archived / "routine.yaml").resolve()) == sealtable.CONFIG.refusal
    assert_sealed(ctx, archived, ("routine.yaml",))
    assert write_gate(ctx, (archived / "main.md").resolve()) is None
    assert jail_sh(ctx, f"echo ok > {archived}/main.md").returncode == 0


def test_no_command_can_plant_a_routine_directly_under_the_home(world):
    """The name is still free in a directory that holds none; such a directory cannot be made in,
    or moved into, the home, whose own level takes no new entry."""
    own, _other, server = world
    control = own.parent / ".control"
    control.mkdir(exist_ok=True)
    ctx = granted(own, server, own.parent)
    assert jail_sh(ctx, f"mkdir {control}/x && echo a: 1 > {control}/x/routine.yaml").returncode == 0
    for source in (f"{control}/x", f"{own}/state"):
        assert jail_sh(ctx, f"mv {source} {own.parent}/planted").returncode != 0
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
    ctx = granted(own, server, own.parent)
    assert jail_sh(ctx, f"echo pwned >> {own}/alias.yaml").returncode != 0
    assert jail_sh(ctx, f"echo pwned >> {own}/all/routine.yaml").returncode != 0
    assert jail_sh(ctx, f"echo x > {other}/out/x").returncode != 0
    (own / "peer").symlink_to(other)
    (own / "far").symlink_to(outside)
    for bare in (granted(own, server), granted(own, server, own.parent)):
        assert jail_sh(bare, f"echo pwned >> {own}/peer/routine.yaml").returncode != 0
        assert jail_sh(bare, f"echo x > {own}/far/x").returncode != 0
    assert str(own / "far") not in spec_of(granted(own, server))["ro"]
    assert jail_sh(granted(own, server, outside), f"echo x > {own}/far/x").returncode == 0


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
    return home, talk, granted(own, server, home, actions=frozenset({"shell"}))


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
        ctx = granted(own, server, own.parent)
    before = (talk / "routine.yaml").read_bytes()
    assert jail_sh(ctx, f"chmod 311 {home}").returncode == 0
    try:
        with pytest.raises(sandbox.SandboxRefusal, match=str(home)):
            jail_sh(ctx, f"echo pwned >> {talk}/routine.yaml")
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
    assert_sealed(ctx, talk, ("routine.yaml",))


def test_a_sibling_that_cannot_be_searched_is_sealed_and_breaks_no_call(world):
    own, other, server = world
    ctx = granted(own, server, own.parent)
    assert jail_sh(ctx, f"chmod 600 {other}").returncode == 0
    try:
        assert jail_sh(ctx, "echo fine > state/x").returncode == 0
        assert jail_sh(ctx, f"chmod 700 {other}; echo pwned >> {other}/routine.yaml").returncode != 0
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
    ctx = granted(own, server, home if shape == "conversations" else own.parent)
    os.mkfifo(own / "state" / "go")
    with subprocess.Popen(
        wrapped(ctx, f"echo up; read go < {own}/state/go; echo pwned >> {arrival}/routine.yaml"),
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
    assert_sealed(granted(own, server, disk.parent), archived, ("routine.yaml",))
