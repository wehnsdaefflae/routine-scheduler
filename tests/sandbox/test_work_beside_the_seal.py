"""What the seal leaves alone: a run's unsealed places take new files with a broad root as without one,
git records work in the routine's own repository, a root with no routine under it is one rule, and a
write the seal refused says why."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from jail_builders import needs_landlock
from rsched.engine.actions.executor import dispatch
from rsched.engine.files.seals import write_gate
from rsched.engine.observations.render import format_observation
from rsched.sandbox import rootseal, sandbox, sealtable
from rsched.sandbox.jailnotes import CARVED_NOTE
from sealed_routines import (
    assert_sealed,
    child_of,
    granted,
    jail_sh,
    sealed_world,
    spec_of,
)

pytestmark = needs_landlock

GIT = "git -c user.name=t -c user.email=t@t -c commit.gpgsign=false"


@pytest.fixture
def world(tmp_path, make_routine, monkeypatch):
    return sealed_world(tmp_path, make_routine, monkeypatch)


@pytest.mark.slow     # waits for a jailed shell
@pytest.mark.parametrize("broad", [False, True])
def test_the_own_dirs_unsealed_places_take_new_files_and_its_top_level_does_not(world, broad):
    """The same answers with a broad root as without one."""
    own, _other, server = world
    ctx = granted(own, server, *([own.parent] if broad else []))
    for command in ("echo x > state/new.json", "mkdir -p state/deep/er",
                    "echo x > scripts/new.py", "mkdir artifacts/out && echo x > artifacts/out/f",
                    "echo x >> notes.md", "cat routine.yaml main.md LEDGER.md",
                    "mv state/new.json artifacts/moved.json"):
        res = jail_sh(ctx, command)
        assert res.returncode == 0, f"{command}: {res.stderr}"
    for command in ("echo x > brand-new.md", "mkdir brand-new", "rm notes.md"):
        res = jail_sh(ctx, command)
        assert res.returncode != 0 and "ermission denied" in res.stderr, command


def test_a_broad_root_still_opens_what_holds_no_routine(world, tmp_path):
    """Siblings that are no routine dir stay whole; the expanded levels take no new entry."""
    own, _other, server = world
    control = own.parent / ".control" / "group-stores" / "s"
    control.mkdir(parents=True)
    ctx = granted(own, server, own.parent)
    assert jail_sh(ctx, f"mkdir {control}/notes && echo x > {control}/notes/a.md").returncode == 0
    assert jail_sh(ctx, f"cat {own.parent}/other/.memory/../main.md").returncode == 0
    assert jail_sh(ctx, f"mkdir {own.parent}/newcomer").returncode != 0


def test_a_config_inside_the_control_directory_does_not_close_it(world):
    """Only the archive holds run directories below the home: everything else hidden there is
    a store that its writers replace files in."""
    own, _other, server = world
    control = own.parent / ".control"
    (control / "snap").mkdir(parents=True)
    (control / "snap" / "routine.yaml").write_text("a: 1\n", encoding="utf-8")
    (control / "routine.yaml").write_text("a: 1\n", encoding="utf-8")
    for root in (own.parent, control):
        assert jail_sh(granted(own, server, root), f"echo q > {control}/r.tmp && mv {control}/r.tmp "
                                            f"{control}/restart.request").returncode == 0


def test_recipe_authoring_lifts_the_recipe_under_a_broad_root_too(world):
    own, _other, server = world
    ctx = granted(own, server, own.parent, recipe_unlocked=True)
    assert jail_sh(ctx, "echo x >> main.md && echo x > stages/a.md && echo x >> tuning.yaml"
               ).returncode == 0
    assert_sealed(ctx, own, ("routine.yaml", ".memory", "LEDGER.md"))


def test_a_child_works_freely_in_its_own_workspace_and_in_no_siblings(world):
    own, _other, server = world
    parent = granted(own, server)
    child, sibling = child_of(parent, 1), child_of(parent, 2)
    res = jail_sh(child, "mkdir -p artifacts && echo x > artifacts/a.md && echo x > new.csv")
    assert res.returncode == 0, res.stderr
    assert jail_sh(child, f"echo x > {own}/state/from-child.json").returncode == 0
    assert jail_sh(child, f"echo x > {sibling.run_dir}/x").returncode != 0
    grandchild = child_of(child, 3)
    assert jail_sh(grandchild, f"echo x > new.csv && echo x > {child.run_dir}/y").returncode == 0


def test_the_nested_engine_files_are_the_file_gates_alone(world):
    """Withholding a file under `state/` would mean mounting `state/` child by child, and no
    command could then create a file there. The gate refuses them; the jail does not."""
    own, _other, server = world
    ctx = granted(own, server, own.parent, jobs="on")
    nested = [s for s in sealtable.SEALS if not s.jailed]
    assert {s.name.split("/")[0] for s in nested} == {"state"}
    for seal in nested:
        assert write_gate(ctx, (own / seal.name).resolve()) == seal.refusal
        assert jail_sh(ctx, f"echo x > {seal.name}").returncode == 0


# ---- git in a routine's own repository -------------------------------------------------------


@pytest.mark.slow     # waits for git and the jail, a dozen times over
@pytest.mark.parametrize("broad", [False, True])
def test_git_records_work_and_says_so_when_it_cannot_rewrite_the_config(world, broad):
    """`status`, `add` and `commit` work. A command that must replace `routine.yaml` names it as
    an error and leaves its content; git itself has by then replaced files it could, and a
    switch of revision even exits 0. A broad root changes none of these answers."""
    own, _other, server = world
    ctx = granted(own, server, *([own.parent] if broad else []))

    def outside(command: str) -> None:
        subprocess.run(["bash", "-c", command], cwd=own, check=True, capture_output=True)

    outside(f"rm -rf .git && git init -q -b main . && echo one > state/s && {GIT} add -A"
            f" && {GIT} commit -qm one && echo '# two' >> routine.yaml && echo two > state/s"
            f" && {GIT} commit -qam two")
    now = (own / "routine.yaml").read_bytes()

    work = jail_sh(ctx, f"echo x > state/new && {GIT} status -s && {GIT} add state/new "
                    f"&& {GIT} commit -qm three && {GIT} log --oneline | wc -l")
    assert work.returncode == 0 and work.stdout.split()[-1] == "3", work.stderr

    for command, fails in ((f"{GIT} reset --hard HEAD~2", True),
                           (f"{GIT} checkout HEAD~2 -- routine.yaml", True),
                           (f"{GIT} checkout -q HEAD~2", False)):
        res = jail_sh(ctx, command)
        assert "routine.yaml" in res.stderr, (command, res)
        assert (res.returncode != 0) is fails, (command, res)
        assert (own / "routine.yaml").read_bytes() == now
        outside(f"{GIT} checkout -qf main && {GIT} reset -q --hard")

    outside("echo '# operator edit' >> routine.yaml")
    edited = (own / "routine.yaml").read_bytes()
    res = jail_sh(ctx, f"{GIT} stash")
    assert res.returncode != 0 and "routine.yaml" in res.stderr
    assert (own / "routine.yaml").read_bytes() == edited


def test_the_observation_of_a_refused_write_names_the_sealed_file(world):
    """What the RUN reads, a revision switch that exits 0 included."""
    own, _other, server = world
    setup = (f"rm -rf .git && git init -q . && {GIT} add -A && {GIT} commit -qm 1"
             f" && echo '# 2' >> routine.yaml && {GIT} commit -qam 2")
    subprocess.run(["bash", "-c", setup], cwd=own, check=True, capture_output=True)
    ctx = granted(own, server, own.parent, actions=frozenset({"shell"}))
    for command in ("echo x > routine.yaml", "git reset --hard HEAD~1", "git checkout -q HEAD~1"):
        obs = dispatch({"kind": "shell", "command": command}, ctx)
        assert "routine.yaml" in str(obs.get("stderr", "")), obs


# ---- what a routine without such a root pays, and what a run is told ---------------------------


def test_a_root_with_no_sealed_path_beneath_it_is_one_rule(world, tmp_path):
    own, _other, server = world
    plain = tmp_path / "plain"
    (plain / "sub").mkdir(parents=True)
    spec = spec_of(granted(own, server, plain))
    assert str(plain) in spec["rw"] and str(plain / "sub") not in spec["rw"]
    assert "carved" not in spec


def test_a_plain_root_looks_at_no_home_and_composes_whole_tree_rules(world, tmp_path, monkeypatch):
    own, _other, server = world
    plain = tmp_path / "plain"
    plain.mkdir()
    looked = []
    real = os.scandir
    monkeypatch.setattr(os, "scandir", lambda at=".": looked.append(str(at)) or real(at))
    for roots in ((), (plain,), (own.parent / ".control",)):
        spec = spec_of(granted(own, server, *roots))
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
    ctx = granted(own, server, own.parent, plain, actions=frozenset({"shell"}))
    note = f"[note] {own.parent}: {CARVED_NOTE}"
    for command in (f"mkdir {own.parent}/new", f"sed -i s/a/b/ {other}/main.md"):
        obs = dispatch({"kind": "shell", "command": command}, ctx)
        assert obs["exit"] != 0 and note in format_observation(obs), obs
    for command in ("false", "echo fine"):
        assert "[note]" not in format_observation(
            dispatch({"kind": "shell", "command": command}, ctx))
    ctx = granted(own, server, plain, actions=frozenset({"shell"}))
    assert "[note]" not in format_observation(
        dispatch({"kind": "shell", "command": f"mkdir {own.parent}/new"}, ctx))
