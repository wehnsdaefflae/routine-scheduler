"""Between composing a jail and applying it: a root swapped for a link refuses the call, a rule set too
large is refused by name, one of thousands of entries still applies, and a refusal reaches the run as
the jail's word and never as the command's failure."""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from jail_builders import needs_landlock
from rsched.engine.actions import scriptcall, utilcall
from rsched.engine.actions.executor import dispatch
from rsched.engine.observations.render import format_observation
from rsched.sandbox import landlock, rootseal, sandbox
from rsched.sandbox.microvm import microvm
from sealed_routines import granted, jail_sh, sealed_world, spec_of, wrapped, wrapped_argv

pytestmark = needs_landlock


@pytest.fixture
def world(tmp_path, make_routine, monkeypatch):
    return sealed_world(tmp_path, make_routine, monkeypatch)


@pytest.mark.slow     # waits for thousands of files and four jailed commands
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
    ctx = granted(own, server, own.parent)
    assert sum(map(len, spec_of(ctx)["under"].values())) > entries
    for d in (dirs[0], dirs[-1]):
        last = d / f"some-top-level-entry-{per_dir - 1:03d}.md"
        assert jail_sh(ctx, f"echo ok > {last}").returncode == 0
        assert jail_sh(ctx, f"echo pwned > {d}/routine.yaml").returncode != 0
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
        wrapped(granted(own, server, own.parent), "true")
    assert re.search(rf"{own.parent}/other alone has \d+ entries", str(refused.value))


def test_a_guest_shares_an_expanded_root_whole_and_its_own_landlock_narrows_it(world):
    """The guest runs the same spec, so it needs the root present, not one share per child —
    and a sealed FILE's unsealed neighbours must not cost the call its guest."""
    own, _other, server = world
    ctx = granted(own, server, own.parent)
    spec = spec_of(ctx)
    assert spec["carved"] == [str(own.parent.resolve())]
    assert not any(Path(p) == own / "routine.yaml" for p in spec["rw"])
    composed = microvm.compose(spec, own)
    assert not isinstance(composed, str), composed
    rows = {path: how for _tag, path, how in composed[0]}
    assert rows[str(own.parent.resolve())] == "rw"
    assert not any(p.startswith(f"{own.parent}/") for p in rows)


def test_a_run_directory_that_arrives_while_composing_is_not_opened(world, monkeypatch):
    own, other, server = world
    late = own.parent / "late"
    real = rootseal._sealed_tree

    def then_it_arrives(policy, roots):
        tree = real(policy, roots)
        other.rename(late)
        return tree

    monkeypatch.setattr(rootseal, "_sealed_tree", then_it_arrives)
    res = jail_sh(granted(own, server, own.parent), f"echo pwned >> {late}/routine.yaml")
    assert res.returncode != 0
    assert "pwned" not in (late / "routine.yaml").read_text(encoding="utf-8")


def _swap(ctx, at: Path, target: Path) -> None:
    assert jail_sh(ctx, f"mv {at} {at}.bak && ln -s {target} {at}").returncode == 0


@pytest.mark.parametrize("depth", ["root", "above-the-root"])
def test_a_root_replaced_by_a_link_after_composing_refuses_the_call(world, depth):
    own, other, server = world
    store = own.parent / ".control" / "stores" / "s"
    store.mkdir(parents=True)
    (other / "s").mkdir()
    cmd = wrapped(granted(own, server, store), f"echo pwned >> {other}/routine.yaml; "
                                             f"echo pwned > {other}/s/x")
    at, target = (store, other) if depth == "root" else (store.parent, other)
    _swap(granted(own, server, own.parent), at, target)
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    assert res.returncode == landlock.EXIT_SANDBOX_FAILED and str(store) in res.stderr
    assert "pwned" not in (other / "routine.yaml").read_text(encoding="utf-8")
    assert not (other / "s" / "x").exists()


def test_a_read_root_replaced_by_a_link_opens_nothing_and_a_linked_one_is_read(world, tmp_path):
    own, _other, server = world
    (store := own.parent / ".control" / "s").mkdir(parents=True)
    (store / "k").write_text("mine", encoding="utf-8")
    (alias := own.parent / ".control" / "alias").symlink_to(store)
    ctx = granted(own, server)
    ctx.routine.fs_read_roots = [alias]
    assert jail_sh(ctx, f"cat {alias}/k").stdout == "mine"
    ctx.routine.fs_read_roots = [store]
    cmd = wrapped(ctx, f"cat {store}/k")
    store.rename(store.with_name("s.bak"))
    store.symlink_to(store.with_name("s.bak"))
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    assert res.returncode == landlock.EXIT_SANDBOX_FAILED and not res.stdout
    assert res.stderr == (f"sandbox: {store} was replaced by a symbolic link while the jail was "
                          f"being built. The command was not run.\n")


@pytest.mark.slow     # races jails against the flipping for six seconds
def test_a_root_flipped_by_a_running_command_never_opens_its_target(world):
    """A jailed command that swaps its own root for a link, over and over, while the next calls are
    composed and applied. A refused call is safe too. One call composed before the flipping began is
    applied beside each fresh one, so a jail that follows the link is met within a few rounds."""
    own, other, server = world
    store = own.parent / ".control" / "s"
    store.mkdir(parents=True)
    ctx = granted(own, server, own.parent, store)
    write = f"echo pwned >> {other}/routine.yaml"
    composed = wrapped(granted(own, server, store), write)
    flip = ("import ctypes, os\nlibc = ctypes.CDLL(None)\n"
            f"os.symlink({str(other)!r}, {str(store) + '2'!r})\nprint('up', flush=True)\n"
            f"while True: libc.renameat2(-100, {os.fsencode(store)!r}, -100, "
            f"{os.fsencode(store) + b'2'!r}, 2)")
    with subprocess.Popen(wrapped_argv(ctx, [sys.executable, "-c", flip]),
                          stdout=subprocess.PIPE, text=True) as racer:
        try:
            assert racer.stdout is not None and racer.stdout.readline() == "up\n"
            until = time.monotonic() + 6
            while time.monotonic() < until:
                with contextlib.suppress(sandbox.SandboxRefusal):   # refused is safe too
                    jail_sh(ctx, write)
                subprocess.run(composed, capture_output=True, timeout=60, check=False)
                assert "pwned" not in (other / "routine.yaml").read_text(encoding="utf-8")
        finally:
            racer.kill()


# ---- how a refusal reads ---------------------------------------------------------------------


def test_a_jail_refusal_reaches_the_run_as_one_and_not_as_the_commands_failure(world, monkeypatch):
    own, other, server = world
    (store := own.parent / ".control" / "s").mkdir(parents=True)
    ctx = granted(own, server, store, actions=frozenset({"shell"}))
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
    ctx = granted(own, server)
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
    ctx = granted(own, server)
    action = {"kind": "script", "name": "poll", "args": []}
    err = "sandbox: /x was replaced."
    monkeypatch.setattr(scriptcall.scripts, "run_script", lambda *_a, **_k: (2, "", err))
    obs = scriptcall.do_script(action, ctx)
    assert "usage" not in obs and "NOT run — the jail refused it" in format_observation(obs)
    err = "usage: poll [--json]"
    assert "usage" in scriptcall.do_script(action, ctx)
